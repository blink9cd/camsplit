# camsplit

camsplit splits a long home-video tape, digitized to one file, into standalone clips at
every camera stop, working offline: nothing it reads or writes leaves the machine. It
finds each recording boundary from the picture's hard cuts, from the snow, blue, or
black fields between recordings, and from the camcorder's burned-in date stamp. It
trims the junk, keeps the audio, and reports every cut it made and every one it
turned down.

It carries ten commands:

| Command | What it does |
| --- | --- |
| `synth` | Writes a synthetic test tape, with its ground truth beside it |
| `analyze` | Finds every recording boundary on a tape and writes the plan to cut it by, with a review page |
| `replan` | Decides again from a run's saved signals, in seconds, without reading the tape |
| `cut` | Encodes one clip per recording a plan names |
| `split` | Runs `analyze` and then `cut` on each tape |
| `evaluate` | Scores a plan against a hand-made split of the same tape, a reviewed boundary list for it, or both |
| `categorize` | Sorts clips into dated and undated folders by their date stamp, with a text record and a local transcript of each |
| `compare` | Renders a clip's excerpt before and after each candidate cleanup filter, as a side-by-side video and stills, or with `--audio` as a pair of audio players |
| `clean` | Cleans every clip of a clips folder through one cleanup chain, into a new folder beside it |
| `keep` | Copies chosen work outputs into a destination folder without overwriting, and retires the work area |

This page is the front door. The reference for every command, option, file, and rule is
[camsplit.md](camsplit.md).

camsplit was written for, and calibrated on, its author's own family tapes. Where
`camsplit.md` and the code say "the owner", they mean that author and those tapes, none
of which ship here: every tape, clip, and frame in this repository is synthetic, and the
calibration figures quoted are aggregates.

## Requirements

- Python 3.12 or newer, the release `requires-python` names in `pyproject.toml`.
- `ffmpeg` and `ffprobe` on `PATH`, and `tesseract` as well for `analyze`, `split`, and
  `categorize`; a missing one is named, with exit 2. `synth`, `cut`, and `split` encode
  with `ffmpeg`'s `libx264` and `aac` encoders, and `clean` and a picture `compare` with
  its `libx264`, so the `ffmpeg` build must carry both.
- For `categorize`'s local Whisper transcript, `whisper-cli` on `PATH` (`brew install
  whisper.cpp` puts it there) and two model files, `ggml-large-v3-turbo.bin` and
  `ggml-silero-v6.2.0.bin`, in camsplit's models folder, whose exact path `categorize
  --help` prints; `--whisper-model` and `--vad-model` name copies kept elsewhere.
  camsplit never downloads a model. `--no-transcript` makes no transcript and needs
  neither. [camsplit.md](camsplit.md), *Prerequisites*, has the steps.

## Install

camsplit needs Python 3.12 or newer, and a bare `python3` is often older (macOS's own
is 3.9). Check the interpreter you will use first:

```bash
python3.12 --version
```

If that command is missing, or prints a release older than 3.12, install a newer Python
(from python.org, or your package manager's `python3.12` or later) and use its name in
place of `python3.12` below. Install into a virtual environment, because Homebrew and
Debian Python refuse a system-wide `pip install`:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install .
```

Inside the active virtual environment, `python` is that interpreter, which is the one
every command below uses.

`pip install .` installs the pinned packages camsplit imports, listed under
`[project].dependencies` in `pyproject.toml`: PySceneDetect (the hard-cut detector),
OpenCV (its video backend, which also draws the synthetic date stamp), numpy,
platformdirs (where `categorize` finds its models folder), and PySceneDetect's own
requirements. The pins and the license of each live in
`pyproject.toml`, the one place they are kept. Installing adds none of camsplit's own
code to the environment and no `camsplit` command: run `python camsplit.py COMMAND` from the clone's root
folder.

camsplit imports two small libraries, each vendored whole at the top of this repository
with its own tests and doc: `stdio_utf8`, which keeps its output UTF-8 on every console,
and `bounded_run`, which runs each external program under a timeout that kills its whole
process tree. `live_pid_guard` ships for `bounded_run`'s own tests. Each has its
reference beside it: [stdio_utf8/stdio_utf8.md](stdio_utf8/stdio_utf8.md),
[bounded_run/bounded_run.md](bounded_run/bounded_run.md) and
[live_pid_guard/live_pid_guard.md](live_pid_guard/live_pid_guard.md).

## Quick start

camsplit does not digitize tapes: capture each tape to a single video file first, with
any capture setup. camsplit reads that file, which must be:

- one file per tape, in any container and codec that `ffmpeg`, `ffprobe`, and OpenCV (the
  decoder PySceneDetect uses) can all read, such as H.264 in MP4;
- at a constant frame rate, since the cut rules count decoded frames and PySceneDetect
  counts timestamps, and the two agree only then. `ffprobe -v error -select_streams v:0
  -show_entries stream=r_frame_rate,avg_frame_rate <tape>` prints two equal rates for
  such a file; re-encode a variable-rate capture to a constant rate with `ffmpeg` first;
- of any resolution whose width and height are both even, since `cut` encodes the clips
  as `yuv420p`, which cannot take an odd one;
- with or without audio: a tape's audio is kept in its clips when it has some.

camsplit works in an **area**: a folder holding an `inputs` folder with the tapes. It
writes everything under a `work` folder beside `inputs`, one numbered run folder per run,
and never changes, moves, or deletes a tape. Make the area outside this clone (see
*Personal data*), here `~/tapes`, and put the digitized tape in its `inputs` folder:

```bash
mkdir -p ~/tapes/inputs
```

Then, with the virtual environment active, from the clone's root folder:

```bash
python camsplit.py split --input ~/tapes/inputs/tape.mp4
```

That analyzes the tape, writes `~/tapes/work/tape/run-01/` with the plan, the review page
and the clips, and prints `OK <tape> -> <clips folder> (<n> clips)`. To check the plan
before encoding anything, run `analyze` instead, open its `report.html`, edit
`plan.json` if a boundary is wrong, and then `cut` it:

```bash
python camsplit.py analyze --input ~/tapes/inputs/tape.mp4
python camsplit.py cut --input ~/tapes/inputs/tape.mp4 --plan ~/tapes/work/tape/run-01/plan.json
```

Every argument is a named option, and each command's `--help` lists its options with
their defaults. [camsplit.md](camsplit.md) covers the area, each
command, the plan and signals files, every boundary kind and the rule behind it, and the
exit codes.

## Samples

[samples/README.md](samples/README.md) is a hand run anyone can repeat with no footage:
`synth` writes the built-in demo tape into a fresh temporary folder, `split` analyzes and
cuts it, and the page's tables give the four clips, the three boundaries, and the one
rejected cut the run must find. `evaluate --truth` then scores the run against the
reviewed boundary list beside it, `categorize --no-transcript` sorts the clips by their
dates, and `compare` renders the cleanup filters on an aged copy of the tape, picture
and sound.
[samples/clean.md](samples/clean.md) carries on from it, running `clean` over aged
copies of the clips.

## Tests

Install the `test` extra into the same venv, which adds the test-only libraries:
Hypothesis and the `mypy` type checker.

```bash
pip install '.[test]'
```

The root's `test_camsplit.py` runs camsplit's whole suite, every test file in `tests/`
folded into one run, and each vendored library's folder has one test file of its own
that runs that library's whole suite. This loop, run from the clone's root folder, runs
the four and lists any that failed:

```bash
failed=""
for suite in test_camsplit.py stdio_utf8/test_stdio_utf8.py \
  bounded_run/test_bounded_run.py live_pid_guard/test_live_pid_guard.py; do
  python "$suite" || failed="$failed $suite"
done
echo "failed:${failed:- none}"
```

The unit suites fake every program on `PATH`. The live suites, which render synthetic
tapes and run the real `ffmpeg`, `ffprobe`, and `tesseract`, skip when the programs they
need are missing. No suite reads a tape of yours or writes outside a temporary folder.

To type-check, run `mypy .` from the clone's root folder, with the `test` extra
installed: `pyproject.toml` carries its settings, including the library folders it needs
on its path.

## Personal data

A tape of a family's life is personal footage. camsplit writes everything it makes under
the tape's own area, so keep that area outside any git work tree; the `.gitignore` here
ignores an `inputs`, `reviewed`, or `work` folder left in a clone by mistake. Every tape,
clip, frame, recipe, and truth file in this repository is synthetic, and the demo's dates
are invented.

## Limitations

camsplit is calibrated on little footage, and a few kinds of recording change it misses
or invents. [camsplit.md](camsplit.md), *Limitations*, lists each one, with what to
check in a run's report and which option to move.

## The export record

`export-record.json` is written by the export tool that built this repository from its
author's source tree. It records the name, the version, the source commit, and the SHA-256 of
every file, so the files here can be checked against what was built. Nothing reads it
when camsplit runs.

## License

GNU Affero General Public License v3.0 or later; see `LICENSE`.
