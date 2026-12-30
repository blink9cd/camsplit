"""Safe, bounded cover art and picture preview loading for the Dock PageApp UI.

Provides pure stdlib header parsers for PNG, JPEG (SOF0/SOF1/SOF2), and WebP
(VP8/VP8L/VP8X) dimensions, MIME detection, bounded no-symlink picture loading
returning base64 ``data:`` URLs, and album/item cover discovery (sidecar image
files first, then optional embedded audio art via ``mutagen`` behind an
injectable extraction seam).

Entry point assumptions: imported with ``dock_kit/src`` and sibling
``atomic_write`` on ``sys.path``. Never raises on corrupt, truncated, missing,
symlinked, or oversized files — returns ``None``.
"""

from __future__ import annotations

import base64
import importlib
import os
import struct
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

import atomic_write

#: Default maximum bytes read for a single cover or picture preview (2 MB).
DEFAULT_MAX_BYTES: Final = 2_000_000
#: Standard sidecar cover filenames tried in order (case-insensitive).
STANDARD_COVER_NAMES: Final[tuple[str, ...]] = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "cover.webp",
    "folder.jpg",
    "folder.png",
    "front.jpg",
    "front.png",
)
#: Audio file extensions searched when embedded cover extraction is enabled.
AUDIO_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".mp3", ".flac", ".m4a", ".ogg", ".opus"}
)

_PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_SOI: Final = b"\xff\xd8"
_JPEG_SOF_MARKERS: Final = frozenset({0xC0, 0xC1, 0xC2})
_JPEG_STOP_MARKERS: Final = frozenset({0xD9, 0xDA})


def detect_image_mime(data: bytes) -> str | None:
    """Return ``image/png``, ``image/jpeg``, ``image/webp``, or ``None``."""
    if data.startswith(_PNG_MAGIC):
        return "image/png"
    if data.startswith(_JPEG_SOI):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Parse ``(width, height)`` from PNG, JPEG, or WebP header bytes, or ``None``."""
    mime = detect_image_mime(data)
    if mime == "image/png":
        return _parse_png_dimensions(data)
    if mime == "image/jpeg":
        return _parse_jpeg_dimensions(data)
    if mime == "image/webp":
        return _parse_webp_dimensions(data)
    return None


def _parse_png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Parse PNG IHDR width and height."""
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return (width, height) if width > 0 and height > 0 else None


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """Parse JPEG SOF0/SOF1/SOF2 width and height."""
    offset = 2
    total = len(data)
    while offset < total:
        if data[offset] != 0xFF:
            return None
        while offset < total and data[offset] == 0xFF:
            offset += 1
        if offset >= total:
            return None
        marker = data[offset]
        offset += 1
        if marker in _JPEG_STOP_MARKERS:
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if offset + 2 > total:
            return None
        seg_len = struct.unpack(">H", data[offset : offset + 2])[0]
        if seg_len < 2 or offset + seg_len > total:
            return None
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                return None
            height, width = struct.unpack(">HH", data[offset + 3 : offset + 7])
            return (width, height) if width > 0 and height > 0 else None
        offset += seg_len
    return None


def _parse_webp_dimensions(data: bytes) -> tuple[int, int] | None:
    """Parse WebP VP8, VP8L, or VP8X width and height."""
    if len(data) < 16:
        return None
    chunk = data[12:16]
    if chunk == b"VP8 ":
        if len(data) < 30 or data[23:26] != b"\x9d\x01\x2a":
            return None
        raw_w, raw_h = struct.unpack("<HH", data[26:30])
        width, height = raw_w & 0x3FFF, raw_h & 0x3FFF
        return (width, height) if width > 0 and height > 0 else None
    if chunk == b"VP8L":
        if len(data) < 25 or data[20] != 0x2F:
            return None
        bits = struct.unpack("<I", data[21:25])[0]
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return (width, height)
    if chunk == b"VP8X":
        if len(data) < 30:
            return None
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return (width, height)
    return None


def _encode_image_preview(data: bytes) -> dict[str, object] | None:
    """Encode recognized image bytes into a preview dict with optional dimensions."""
    mime = detect_image_mime(data)
    if mime is None:
        return None
    encoded = base64.b64encode(data).decode("ascii")
    result: dict[str, object] = {"data_url": f"data:{mime};base64,{encoded}"}
    dims = parse_image_dimensions(data)
    if dims is not None:
        width, height = dims
        result["width"] = width
        result["height"] = height
        result["square"] = width == height
    return result


def load_picture_preview(
    path: Path, *, max_bytes: int = DEFAULT_MAX_BYTES
) -> dict[str, object] | None:
    """Read a regular non-symlink image file up to *max_bytes* into a preview dict."""
    if max_bytes <= 0:
        return None
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=max_bytes).data
    except OSError:
        return None
    return _encode_image_preview(raw)


def _spec_options(cover_spec: object) -> tuple[tuple[str, ...], bool]:
    """Extract ordered lowercase candidate names and embedded flag from *cover_spec*."""
    custom: list[str] = []
    embedded = False
    if isinstance(cover_spec, Mapping):
        raw_files = cover_spec.get("files")
        if isinstance(raw_files, Sequence) and not isinstance(raw_files, str | bytes):
            custom = [str(name).lower() for name in raw_files if isinstance(name, str)]
        embedded = cover_spec.get("embedded") is True
    elif cover_spec is not None:
        attr_files = getattr(cover_spec, "files", ())
        custom = [str(name).lower() for name in attr_files if isinstance(name, str)]
        embedded = getattr(cover_spec, "embedded", False) is True
    ordered = tuple(dict.fromkeys([*custom, *STANDARD_COVER_NAMES]))
    return ordered, embedded


def _is_link_like(path: Path) -> bool:
    """True when *path* is a symlink or Windows reparse point."""
    try:
        info = path.lstat()
    except OSError:
        return True
    return atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    )


def _find_sidecar(
    folder: Path, names: tuple[str, ...], max_bytes: int
) -> dict[str, object] | None:
    """Return the first valid sidecar image preview in *folder* matching *names*."""
    entries_by_lower: dict[str, Path] = {}
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                candidate = Path(entry.path)
                if _is_link_like(candidate):
                    continue
                entries_by_lower.setdefault(entry.name.lower(), candidate)
    except OSError:
        return None
    for name in names:
        match = entries_by_lower.get(name)
        if match is None:
            continue
        preview = load_picture_preview(match, max_bytes=max_bytes)
        if preview is not None:
            return preview
    return None


def _audio_candidates(item_path: Path, is_dir: bool) -> list[Path]:
    """Return sorted non-symlink audio file candidates for *item_path*."""
    if not is_dir:
        return [item_path] if item_path.suffix.lower() in AUDIO_EXTENSIONS else []
    found: list[Path] = []
    try:
        with os.scandir(item_path) as listing:
            for entry in listing:
                candidate = Path(entry.path)
                if (
                    candidate.suffix.lower() in AUDIO_EXTENSIONS
                    and not _is_link_like(candidate)
                    and candidate.is_file()
                ):
                    found.append(candidate)
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name.lower())


def _extract_embedded_art(
    audio_path: Path,
) -> bytes | None:  # pragma: no cover - optional mutagen dependency seam
    """Extract embedded cover art bytes via optional ``mutagen``, or ``None``."""
    try:
        mutagen = importlib.import_module("mutagen")
        audio = mutagen.File(str(audio_path))
    except Exception:
        return None
    if audio is None:
        return None
    pictures = getattr(audio, "pictures", None)
    if pictures:
        data = getattr(pictures[0], "data", None)
        if isinstance(data, bytes | bytearray):
            return bytes(data)
    tags = getattr(audio, "tags", None)
    if tags is None:
        return None
    # ID3 (MP3) APIC frames
    if hasattr(tags, "getall"):
        for frame in tags.getall("APIC"):
            frame_data = getattr(frame, "data", None)
            if isinstance(frame_data, bytes | bytearray):
                return bytes(frame_data)
    # MP4 / M4A covr atom
    covr = tags.get("covr")
    if covr:
        first = covr[0]
        if isinstance(first, bytes | bytearray):
            return bytes(first)
    # Vorbis / Opus metadata_block_picture
    mbp = tags.get("metadata_block_picture")
    if mbp:
        try:
            flac_mod = importlib.import_module("mutagen.flac")
            pic = flac_mod.Picture(base64.b64decode(mbp[0]))
            if isinstance(pic.data, bytes | bytearray):
                return bytes(pic.data)
        except Exception:
            return None
    return None


def load_cover_preview(
    item_path: Path,
    cover_spec: object,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    extract_embedded: Callable[[Path], bytes | None] | None = None,
) -> dict[str, object] | None:
    """Load a bounded cover preview for *item_path* (sidecar first, then embedded)."""
    if max_bytes <= 0 or _is_link_like(item_path):
        return None
    is_dir = item_path.is_dir()
    if not is_dir and not item_path.is_file():
        return None
    search_dir = item_path if is_dir else item_path.parent
    names, embedded = _spec_options(cover_spec)
    sidecar = _find_sidecar(search_dir, names, max_bytes)
    if sidecar is not None:
        return sidecar
    if not embedded:
        return None
    extractor = _extract_embedded_art if extract_embedded is None else extract_embedded
    for audio_path in _audio_candidates(item_path, is_dir):
        try:
            raw = extractor(audio_path)
        except Exception:
            raw = None
        if raw is None or len(raw) > max_bytes:
            continue
        preview = _encode_image_preview(raw)
        if preview is not None:
            return preview
    return None
