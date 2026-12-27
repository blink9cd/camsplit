"""The live clean run: a folder of synthetic clips, cleaned through camsplit.main by ffmpeg.

Skipped without ffmpeg and ffprobe. The clips folder holds a synthetic tape aged by
ffmpeg (grain, the chroma shifted right, a gray band along the bottom) with its sound,
a moving test pattern woven into bottom-field-first interlaced frames with a tone, a
file named as a clip that is not a video, and a note. One run must clean the two real
clips under their own names, at their own size and length, with their audio copied
packet for packet, deinterlace the woven one bottom field first, fail the broken one,
skip the note, and leave every clip as it was. A second run takes `clean-2`.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import cs_area  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_recipe import parse_recipe  # noqa: E402 - same bootstrap

W, H = 160, 120
RECIPE = '[{"kind": "rec", "seconds": 2, "epoch": "1997-06-14T15:41:07"}]'
#: What ages the synthetic tape, as the samples README ages the demo tape.
AGE_FILTER = (
    "noise=c0s=12:c0f=t+u:c1s=24:c1f=t+u:c2s=24:c2f=t+u,"
    "chromashift=cbh=3:crh=3,"
    "drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=gray:t=fill"
)
AGED, WOVEN, BROKEN = "tape_clip01.mp4", "tape_clip02.mp4", "tape_clip03.mp4"
#: A bound on each helper ffmpeg or ffprobe call, seconds.
LIVE_TIMEOUT_S = 120.0
HAS_TOOLS = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _ffmpeg(*args: str) -> None:
    """Run ffmpeg quietly with `args`, never overwriting."""
    cs_proc.run(["ffmpeg", "-v", "error", "-nostdin", "-n", *args], LIVE_TIMEOUT_S)


def _audio_md5(clip: Path) -> str:
    """The MD5 of `clip`'s audio packets as stored, so a copy matches its source."""
    argv = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", cs_proc.ffmpeg_file(clip),
        "-map", "0:a", "-c", "copy", "-f", "md5", "-",
    ]  # fmt: skip
    return cs_proc.run(argv, LIVE_TIMEOUT_S).stdout.strip()


def _write_clips(clips: Path, scratch: Path) -> None:
    """The aged clip, the woven one, the broken one, and a note."""
    tape = cs_synth_write.write_tape(
        scratch / "tape.mp4", parse_recipe(RECIPE), width=W, height=H
    )
    _ffmpeg("-i", cs_proc.ffmpeg_file(tape), "-vf", AGE_FILTER, "-c:v", "libx264",
            "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy",
            cs_proc.ffmpeg_file(clips / AGED))  # fmt: skip
    _ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate=60:duration=2",
            "-f", "lavfi", "-i", "sine=duration=2",
            "-vf", "tinterlace=mode=interleave_bottom,setfield=prog",
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac",
            cs_proc.ffmpeg_file(clips / WOVEN))  # fmt: skip
    (clips / BROKEN).write_bytes(b"not a video")
    (clips / "notes.txt").write_bytes(b"a note")


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live clean")
class CleanLiveTests(unittest.TestCase):
    tmp: ClassVar[Path]
    clips: ClassVar[Path]
    code: ClassVar[int]
    out: ClassVar[str]
    folder: ClassVar[Path]
    unchanged: ClassVar[bool]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.clips = cls.tmp / "work" / "tape" / "run-01" / "clips"
        cls.clips.mkdir(parents=True)
        _write_clips(cls.clips, cls.tmp)
        before = [cs_area.fingerprint(p) for p in sorted(cls.clips.iterdir())]
        cls.code, cls.out, _ = _cli_case.run_main(
            ["clean", "--clips-dir", str(cls.clips), "--no-audio"]
        )
        after = [cs_area.fingerprint(p) for p in sorted(cls.clips.iterdir())]
        cls.unchanged = before == after
        cls.folder = cls.clips.parent / "clean"

    def _record(self) -> dict[str, object]:
        """clean.json, parsed."""
        doc: dict[str, object] = json.loads(
            (self.folder / "clean.json").read_text(encoding="utf-8")
        )
        return doc

    def test_it_prints_each_clip_and_exits_1_for_the_broken_one(self) -> None:
        self.assertEqual(self.code, 1)
        lines = self.out.splitlines()
        self.assertRegex(lines[0], rf"^OK {AGED} \(")
        self.assertEqual(lines[1], f"OK {WOVEN} (bwdif bff, from idet's counts)")
        self.assertRegex(lines[2], rf"^FAIL {BROKEN}: ")
        self.assertLessEqual(len(lines[2]), 220)
        self.assertEqual(
            lines[3:], ["SKIP notes.txt: not a .mp4 clip", f"-> {self.folder}"]
        )

    def test_each_cleaned_clip_keeps_its_name_size_length_and_sound(self) -> None:
        self.assertEqual(
            sorted(p.name for p in self.folder.iterdir()), ["clean.json", AGED, WOVEN]
        )
        for name in (AGED, WOVEN):
            with self.subTest(clip=name):
                source = cs_probe.probe(self.clips / name)
                cleaned = cs_probe.probe(self.folder / name)
                self.assertEqual((cleaned.width, cleaned.height), (W, H))
                self.assertAlmostEqual(cleaned.duration, source.duration, delta=0.05)
                self.assertEqual(
                    _audio_md5(self.folder / name), _audio_md5(self.clips / name)
                )

    def test_the_record_names_each_choice_and_the_failure(self) -> None:
        clips = self._record()["clips"]
        assert isinstance(clips, list)
        by_name = {c["file"]: c for c in clips}
        woven = by_name[WOVEN]
        self.assertEqual(woven["idet"]["verdict"], "interlaced")
        self.assertEqual(woven["deinterlace"]["parity"], "bff")
        aged = by_name[AGED]
        self.assertEqual(
            aged["deinterlace"]["applied"], aged["idet"]["verdict"] == "interlaced"
        )
        self.assertEqual(by_name[BROKEN]["status"], "FAIL")

    def test_no_part_file_is_left_and_the_clips_are_unchanged(self) -> None:
        self.assertEqual(list(self.folder.glob("*.part*")), [])
        self.assertTrue(self.unchanged)

    def test_a_second_run_with_every_step_off_takes_clean_2(self) -> None:
        code, out, _ = _cli_case.run_main(
            ["clean", "--clips-dir", str(self.clips), "--deinterlace", "off",
             "--band-lines", "0", "--chroma-shift", "0", "--denoise", "none"]
        )  # fmt: skip
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[-1], f"-> {self.clips.parent / 'clean-2'}")
        doc = json.loads(
            (self.clips.parent / "clean-2" / "clean.json").read_text(encoding="utf-8")
        )
        self.assertEqual(doc["clips"][0]["filter"], "null")


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for a live clean")
class ConcatScriptLiveTests(unittest.TestCase):
    def test_an_ffconcat_script_named_as_a_clip_fails_and_nothing_is_cleaned(
        self,
    ) -> None:
        # Read as what it holds, the script would pull in the video beside it, a file
        # clean skips and never lists; read as mp4, as clean reads it, it is no clip.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        clips = tmp / "clips"
        clips.mkdir()
        _ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate=10:duration=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                cs_proc.ffmpeg_file(clips / "source.mkv"))  # fmt: skip
        script = "ffconcat version 1.0\nfile source.mkv\nduration 1\n"
        (clips / AGED).write_text(script, encoding="utf-8", newline="\n")
        code, out, _ = _cli_case.run_main(["clean", "--clips-dir", str(clips)])
        self.assertEqual(code, 1)
        self.assertRegex(out.splitlines()[0], rf"^FAIL {AGED}: ")
        self.assertNotIn(str(tmp), out.splitlines()[0])
        self.assertEqual(
            sorted(p.name for p in (tmp / "clean").iterdir()), ["clean.json"]
        )


if __name__ == "__main__":
    unittest.main()
