"""Tests for cover art and picture preview loading (`dk_cover`)."""

from __future__ import annotations

import base64
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts src/ and sibling utilities on sys.path
import dk_cover  # noqa: E402
from dk_view_spec import CoverSpec  # noqa: E402


def _make_png(width: int, height: int) -> bytes:
    """Build a minimal valid PNG header with an IHDR chunk."""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + ihdr_data
        + b"\x00\x00\x00\x00"
    )


def _make_jpeg(
    width: int,
    height: int,
    *,
    sof_marker: int = 0xC0,
    prefix: bytes = b"",
) -> bytes:
    """Build a minimal JPEG byte sequence with optional prefix segments and SOF."""
    sof_body = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00" * 3
    sof_seg = (
        bytes([0xFF, sof_marker]) + struct.pack(">H", len(sof_body) + 2) + sof_body
    )
    return b"\xff\xd8" + prefix + sof_seg + b"\xff\xd9"


def _make_webp_vp8(width: int, height: int) -> bytes:
    """Build a minimal lossy WebP (VP8 ) header."""
    frame_tag = b"\x00\x00\x00"
    start_code = b"\x9d\x01\x2a"
    dims = struct.pack("<HH", width & 0x3FFF, height & 0x3FFF)
    payload = frame_tag + start_code + dims
    chunk = b"VP8 " + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def _make_webp_vp8l(width: int, height: int) -> bytes:
    """Build a minimal lossless WebP (VP8L) header."""
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + struct.pack("<I", bits)
    chunk = b"VP8L" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def _make_webp_vp8x(width: int, height: int) -> bytes:
    """Build a minimal extended WebP (VP8X) header."""
    flags = b"\x00\x00\x00\x00"
    w_bytes = (width - 1).to_bytes(3, "little")
    h_bytes = (height - 1).to_bytes(3, "little")
    payload = flags + w_bytes + h_bytes
    chunk = b"VP8X" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


class ImageHeaderParserTest(unittest.TestCase):
    """Pure header parsing for PNG, JPEG, and WebP bytes."""

    def test_detect_image_mime(self) -> None:
        self.assertEqual(dk_cover.detect_image_mime(_make_png(10, 10)), "image/png")
        self.assertEqual(dk_cover.detect_image_mime(_make_jpeg(10, 10)), "image/jpeg")
        self.assertEqual(
            dk_cover.detect_image_mime(_make_webp_vp8(10, 10)), "image/webp"
        )
        self.assertIsNone(dk_cover.detect_image_mime(b""))
        self.assertIsNone(dk_cover.detect_image_mime(b"GIF89a"))
        self.assertIsNone(dk_cover.detect_image_mime(b"RIFF\x00\x00\x00\x00WAVE"))

    def test_parse_png_dimensions(self) -> None:
        self.assertEqual(
            dk_cover.parse_image_dimensions(_make_png(320, 240)), (320, 240)
        )
        self.assertIsNone(
            dk_cover.parse_image_dimensions(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
        )
        bad_chunk = (
            b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"XXXX" + b"\x00" * 17
        )
        self.assertIsNone(dk_cover.parse_image_dimensions(bad_chunk))
        self.assertIsNone(dk_cover.parse_image_dimensions(_make_png(0, 100)))

    def test_parse_jpeg_dimensions_and_markers(self) -> None:
        app0 = b"\xff\xe0" + struct.pack(">H", 6) + b"JFIF"
        rst_and_pad = b"\xff\xff\xff\xd0\xff\x01"
        self.assertEqual(
            dk_cover.parse_image_dimensions(
                _make_jpeg(640, 480, sof_marker=0xC0, prefix=app0 + rst_and_pad)
            ),
            (640, 480),
        )
        self.assertEqual(
            dk_cover.parse_image_dimensions(_make_jpeg(800, 800, sof_marker=0xC1)),
            (800, 800),
        )
        self.assertEqual(
            dk_cover.parse_image_dimensions(_make_jpeg(1024, 768, sof_marker=0xC2)),
            (1024, 768),
        )
        # Truncated / malformed JPEG cases
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\x00\x01"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\xff"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\xff\xd9"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\xff\xda\x00\x02"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\xff\xe0\x00"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\xff\xe0\x00\x01"))
        self.assertIsNone(dk_cover.parse_image_dimensions(b"\xff\xd8\xff\xe0\x00\x50"))
        self.assertIsNone(
            dk_cover.parse_image_dimensions(b"\xff\xd8\xff\xc0\x00\x05abc")
        )
        self.assertIsNone(dk_cover.parse_image_dimensions(_make_jpeg(0, 100)))

    def test_parse_webp_dimensions(self) -> None:
        self.assertEqual(
            dk_cover.parse_image_dimensions(_make_webp_vp8(500, 500)), (500, 500)
        )
        self.assertEqual(
            dk_cover.parse_image_dimensions(_make_webp_vp8l(300, 200)), (300, 200)
        )
        self.assertEqual(
            dk_cover.parse_image_dimensions(_make_webp_vp8x(1920, 1080)), (1920, 1080)
        )
        # Truncated / invalid WebP cases
        self.assertIsNone(dk_cover.parse_image_dimensions(b"RIFF\x00\x00\x00\x00WEBP"))
        self.assertIsNone(
            dk_cover.parse_image_dimensions(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
        )
        bad_vp8 = b"RIFF\x20\x00\x00\x00WEBPVP8 \x0a\x00\x00\x00\x00\x00\x00\x00\x00\x00\x10\x00\x10\x00"
        self.assertIsNone(dk_cover.parse_image_dimensions(bad_vp8))
        self.assertIsNone(dk_cover.parse_image_dimensions(_make_webp_vp8(0, 10)))
        self.assertIsNone(
            dk_cover.parse_image_dimensions(b"RIFF\x00\x00\x00\x00WEBPVP8L")
        )
        bad_vp8l = b"RIFF\x20\x00\x00\x00WEBPVP8L\x05\x00\x00\x00\x00\x01\x02\x03\x04"
        self.assertIsNone(dk_cover.parse_image_dimensions(bad_vp8l))
        self.assertIsNone(
            dk_cover.parse_image_dimensions(b"RIFF\x00\x00\x00\x00WEBPVP8X")
        )
        self.assertIsNone(
            dk_cover.parse_image_dimensions(
                b"RIFF\x20\x00\x00\x00WEBPXXXX" + b"\x00" * 20
            )
        )
        self.assertIsNone(dk_cover.parse_image_dimensions(b"not an image"))


class LoadPicturePreviewTest(unittest.TestCase):
    """Bounded, safe loading of single picture previews."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_valid_square_and_nonsquare_png(self) -> None:
        sq = self.tmp / "sq.png"
        sq_bytes = _make_png(400, 400)
        sq.write_bytes(sq_bytes)
        preview = dk_cover.load_picture_preview(sq)
        assert preview is not None
        self.assertEqual(
            preview["data_url"],
            f"data:image/png;base64,{base64.b64encode(sq_bytes).decode('ascii')}",
        )
        self.assertEqual(preview["width"], 400)
        self.assertEqual(preview["height"], 400)
        self.assertTrue(preview["square"])

        rect = self.tmp / "rect.png"
        rect.write_bytes(_make_png(600, 400))
        rect_preview = dk_cover.load_picture_preview(rect)
        assert rect_preview is not None
        self.assertFalse(rect_preview["square"])

    def test_truncated_jpeg_omits_dimensions(self) -> None:
        trunc = self.tmp / "trunc.jpg"
        trunc.write_bytes(b"\xff\xd8\xff\xd9")
        preview = dk_cover.load_picture_preview(trunc)
        assert preview is not None
        self.assertTrue(str(preview["data_url"]).startswith("data:image/jpeg;base64,"))
        self.assertNotIn("width", preview)
        self.assertNotIn("height", preview)
        self.assertNotIn("square", preview)

    def test_rejects_missing_dir_oversized_zero_cap_and_unknown(self) -> None:
        self.assertIsNone(dk_cover.load_picture_preview(self.tmp / "missing.png"))
        self.assertIsNone(dk_cover.load_picture_preview(self.tmp))

        big = self.tmp / "big.png"
        big.write_bytes(_make_png(10, 10) + b"\x00" * 100)
        self.assertIsNone(dk_cover.load_picture_preview(big, max_bytes=32))
        self.assertIsNone(dk_cover.load_picture_preview(big, max_bytes=0))

        text = self.tmp / "note.txt"
        text.write_text("hello", encoding="utf-8", newline="\n")
        self.assertIsNone(dk_cover.load_picture_preview(text))


class LoadCoverPreviewTest(unittest.TestCase):
    """Sidecar discovery and embedded art fallback for album/file items."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_sidecar_in_directory_case_insensitive_and_custom_spec(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        (album / "Cover.PNG").write_bytes(_make_png(500, 500))
        spec = CoverSpec(files=("front.jpg", "cover.png"), embedded=False)
        preview = dk_cover.load_cover_preview(album, spec)
        assert preview is not None
        self.assertEqual(preview["width"], 500)
        self.assertTrue(preview["square"])

    def test_sidecar_in_parent_when_item_is_file(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        track = album / "01.mp3"
        track.write_bytes(b"ID3")
        (album / "folder.jpg").write_bytes(_make_jpeg(300, 300))
        preview = dk_cover.load_cover_preview(
            track, {"files": ["folder.jpg"], "embedded": False}
        )
        assert preview is not None
        self.assertEqual(preview["width"], 300)

    def test_embedded_art_fallback_and_corrupt_handling(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        track1 = album / "01.flac"
        track2 = album / "02.mp3"
        (album / "readme.txt").write_text("notes", encoding="utf-8", newline="\n")
        track1.write_bytes(b"fLaC")
        track2.write_bytes(b"ID3")
        spec = CoverSpec(files=("cover.jpg",), embedded=True)

        def flaky_extract(path: Path) -> bytes | None:
            if path.name == "01.flac":
                raise RuntimeError("corrupt flac")
            return _make_jpeg(600, 600)

        preview = dk_cover.load_cover_preview(
            album, spec, extract_embedded=flaky_extract
        )
        assert preview is not None
        self.assertEqual(preview["width"], 600)

        # Oversized or unrecognized embedded art returns None cleanly
        self.assertIsNone(
            dk_cover.load_cover_preview(
                track2,
                spec,
                max_bytes=16,
                extract_embedded=lambda _p: _make_png(10, 10),
            )
        )
        self.assertIsNone(
            dk_cover.load_cover_preview(
                track2,
                spec,
                extract_embedded=lambda _p: b"not-an-image",
            )
        )
        self.assertIsNone(
            dk_cover.load_cover_preview(
                track2,
                spec,
                extract_embedded=lambda _p: None,
            )
        )

    def test_missing_item_or_non_audio_with_none_spec(self) -> None:
        self.assertIsNone(dk_cover.load_cover_preview(self.tmp / "nope", None))
        note = self.tmp / "note.txt"
        note.write_text("hi", encoding="utf-8", newline="\n")
        self.assertIsNone(dk_cover.load_cover_preview(note, None))
        self.assertIsNone(
            dk_cover.load_cover_preview(
                note, {"embedded": True}, extract_embedded=lambda _p: _make_png(10, 10)
            )
        )

    def test_sidecar_skips_bad_files_and_continues(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        (album / "cover.jpg").write_bytes(b"corrupt")
        (album / "folder.png").write_bytes(_make_png(250, 250))
        preview = dk_cover.load_cover_preview(album, None)
        assert preview is not None
        self.assertEqual(preview["width"], 250)

    def test_cover_spec_with_non_list_files_mapping(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        (album / "front.png").write_bytes(_make_png(128, 128))
        preview = dk_cover.load_cover_preview(
            album, {"files": "not-a-list", "embedded": False}
        )
        assert preview is not None
        self.assertEqual(preview["width"], 128)

    def test_scandir_oserror_link_sidecar_and_non_regular_item(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        (album / "cover.png").write_bytes(_make_png(64, 64))
        with mock.patch.object(os, "scandir", side_effect=OSError("denied")):
            self.assertIsNone(
                dk_cover.load_cover_preview(
                    album,
                    {"embedded": True},
                    extract_embedded=lambda _p: _make_png(10, 10),
                )
            )
        # Sidecar entry skipped when flagged as link-like
        real_link = dk_cover._is_link_like

        def fake_link(path: Path) -> bool:
            return path.name == "cover.png" or real_link(path)

        with mock.patch.object(dk_cover, "_is_link_like", side_effect=fake_link):
            self.assertIsNone(dk_cover.load_cover_preview(album, None))

        # Item that is neither dir nor regular file (e.g. FIFO/device) returns None
        with (
            mock.patch.object(dk_cover, "_is_link_like", return_value=False),
            mock.patch.object(Path, "is_dir", return_value=False),
            mock.patch.object(Path, "is_file", return_value=False),
        ):
            self.assertIsNone(dk_cover.load_cover_preview(album, None))


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
