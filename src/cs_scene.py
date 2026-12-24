"""A clip's scene caption: five masked frames, one question to a local vision model, one line.

`scene_times` picks five times spread evenly across the clip, away from its first and last
half second, where a recording's start and stop blur. Each frame is grabbed by the title
reader's bounded ffmpeg grab, its date stamp's box blacked out by the same mask, and
scaled to CAPTION_WIDTH pixels wide. `describe` sends the five in one request to the
Ollama server the run started, with a prompt that names people only by broad age words
and leaves out on-screen text and dates, so the caption never carries a second date
that could disagree with the stamp's. The answer is untrusted text: `clean_caption` puts
it on one line, removes control characters, and caps it. A failed grab or request, or
an empty answer, makes the caption `failed`.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

import cs_ollama_api
import cs_titles
from cs_categorize_types import ClipSource, Scene
from cs_errors import ProcessError

#: Frames shown to the model per clip, all in one request.
FRAME_COUNT = 5
#: Seconds left out at each end of a clip longer than two of them.
EDGE_S = 0.5
#: The width, in pixels, every frame is scaled to; its height keeps the frame's shape.
CAPTION_WIDTH = 640
#: The longest caption kept, in characters.
MAX_CAPTION_CHARS = 300
#: Seconds the caption request may take, the model's first load from disk included.
GENERATE_TIMEOUT_S = 300.0
#: Unicode categories removed from an answer: controls, invisible format characters
#: (which can reorder what a reader sees), and lone surrogates (which no UTF-8 write takes).
DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})
NO_FRAMES = "the clip has no frame to caption"
EMPTY_ANSWER = "the model gave an empty answer"
#: The one question asked of every clip. People are named only by broad age words, and
#: on-screen text and dates are left to the stamp and title readers.
PROMPT = (
    "These five frames come from one home video clip, in order. Describe the clip in "
    "one plain sentence: the setting, what is happening, and any notable objects. "
    'Refer to people only as "a person", "people", "a child", or "an adult". Never '
    "give a person's gender, name, or relationship to anyone. Do not mention any text, "
    "captions, dates, or times shown on screen. Answer with the sentence alone."
)


def scene_times(duration: float) -> tuple[float, ...]:
    """Up to FRAME_COUNT clip times, sorted and distinct, each before `duration`.

    They sit in the middles of equal slots between EDGE_S and `duration - EDGE_S`, or
    across the whole clip when it is too short for the edges; none for a clip with no
    length, or a NaN or infinite one, which no clip has.
    """
    if not (math.isfinite(duration) and duration > 0):
        return ()
    edge = EDGE_S if duration > 2 * EDGE_S else 0.0
    times = cs_titles.evenly(edge, duration - 2 * edge, FRAME_COUNT)
    # Rounded to the nearest step of the title reader's (whole milliseconds), so a
    # frame lands where its slot's middle is: a clip of 1.2 s is read at 0.56 s, not
    # 0.559 s. Rounding up can reach the clip's end, so a time there is dropped.
    steps = cs_titles.STEPS_PER_S
    return tuple(
        sorted({s for t in times if (s := round(t * steps) / steps) < duration})
    )


def frame_png(image: np.ndarray, box: tuple[int, int, int, int] | None) -> bytes:
    """`image` with the stamp box blacked out, scaled to CAPTION_WIDTH wide, as PNG bytes."""
    masked = cs_titles.mask_stamp(image, box)
    height, width = masked.shape[:2]
    size = (CAPTION_WIDTH, max(1, round(height * CAPTION_WIDTH / width)))
    scaled = cv2.resize(masked, size, interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".png", scaled)
    if not ok:  # pragma: no cover - a decoded uint8 frame always encodes as PNG
        raise ProcessError("could not encode a caption frame")
    return bytes(encoded.tobytes())


# fuzz-target
def clean_caption(text: str) -> str:
    """`text` as one line: whitespace folded, control characters removed, and capped.

    Every whitespace run, line breaks of every kind included, becomes one space; any
    control, format, or surrogate character left is removed; the line is cut to
    MAX_CAPTION_CHARS and trimmed. Never raises.
    """
    kept = "".join(
        char
        for char in " ".join(text.split())
        if unicodedata.category(char) not in DROPPED_CATEGORIES
    )
    return " ".join(kept.split())[:MAX_CAPTION_CHARS].rstrip()


def _frames(source: ClipSource, ffmpeg: str, scratch: Path) -> list[bytes]:
    """The clip's caption frames, each masked, scaled, and encoded; grabbed into `scratch`."""
    return [
        frame_png(
            cs_titles.grab_frame(
                ffmpeg, source.path, t, scratch / f"scene_{n:02d}.png"
            ),
            source.stamp_box,
        )
        for n, t in enumerate(scene_times(source.duration))
    ]


def describe(
    source: ClipSource,
    *,
    ffmpeg: str,
    port: int,
    model: str,
    scratch: Path,
    hidden: Sequence[Path] = (),
) -> Scene:
    """The clip's one-line caption from the server at `port`; a failure makes it `failed`.

    `scratch` must exist; it receives one PNG per frame. The caption records `model`, so
    a later model's captions can be told apart. A failure's reason names no folder of
    `hidden` (the models folder, whose files Ollama's own error text can quote).
    """
    try:
        images = _frames(source, ffmpeg, scratch)
        if not images:
            return Scene("", "failed", NO_FRAMES, model)
        answer = cs_ollama_api.generate(
            port, model=model, prompt=PROMPT, images=images, timeout=GENERATE_TIMEOUT_S
        )
    except (ProcessError, OSError) as exc:
        # ServiceError is a ProcessError: a request that failed is reported like a grab.
        detail = cs_titles.failure_detail(exc, source, (ffmpeg,), scratch, hidden)
        return Scene("", "failed", detail, model)
    text = clean_caption(answer)
    if not text:
        return Scene("", "failed", EMPTY_ANSWER, model)
    return Scene(text, "made", "", model)
