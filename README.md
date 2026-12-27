# camsplit

camsplit splits a long home-video tape, digitized to one file, into standalone clips at
every camera stop. Nothing it reads or writes leaves the machine, and the one connection
its commands make is to an Ollama server they start on the loopback address, with hosted
models turned off. The macOS app's **Setup models** action is the one thing that uses
the network, to download the optional models. It finds each recording boundary from the
picture's hard cuts, from the snow, blue, gray, or black fields between recordings, and from
the camcorder's burned-in date stamp. It trims the junk, keeps the audio, and reports
every cut it made and every one it turned down.

It carries thirteen commands:

| Command | What it does |
| --- | --- |
| `synth` | Writes a synthetic test tape, with its ground truth beside it |
| `analyze` | Finds every recording boundary on a tape and writes the plan to cut it by, with a review page |
| `replan` | Decides again from a run's saved signals, in seconds, without reading the tape |
| `reclock` | Re-runs stamp location and clock reading on a tape's saved signals without re-extracting picture or audio |
| `cut` | Encodes one clip per recording a plan names |
| `split` | Runs `analyze`, `cut`, and (unless `--no-clean`) `clean` on each tape |
| `evaluate` | Scores a plan against a hand-made split of the same tape, a reviewed boundary list for it, or both |
| `categorize` | Sorts clips into dated and undated folders by their date stamp, with a text record, a local scene caption, and a local transcript of each |
| `recategorize` | Re-dates and reorganizes clips in an existing categorized folder without re-running Whisper, Ollama, Tesseract, or `clean` |
| `compile` | Merges dated clips from a categorized folder into chronological day, month, and/or year MP4 compilations with date cards and chapter markers |
| `compare` | Renders a clip's excerpt before and after each candidate cleanup filter, as a side-by-side video and stills, or with `--audio` as a pair of audio players |
| `clean` | Cleans every clip of a clips folder through one cleanup chain (video and audio by default; `--no-audio` to copy audio), into a new folder beside it |
| `keep` | Copies chosen work outputs into a destination folder without overwriting, and retires the work area |

This page is the front door. The reference for every command, option, file, and rule is
[camsplit.md](camsplit.md).

camsplit was written for, and calibrated on, its author's own family tapes. Where
`camsplit.md` and the code say "the owner", they mean that author and those tapes, none
of which ship here: every tape, clip, and frame in this repository is synthetic, and the
calibration figures quoted are aggregates.

## Dock app

On macOS, `dock/dock.py` installs a Dock app, **Camsplit**, that runs camsplit on each
tape dropped on its icon or its window. Each tape is queued and run in turn: the app
splits it into one clip per recording, optionally cleans the clips (`off`, `video`, or
`video+audio`), and then sorts those clips by the date stamped on
them, one tape at a time. A dropped folder queues each tape inside it, at any depth. The
window shows the queue, the running tape's progress, and the history, with each finished
tape's clips under its row, and offers **Show clips**, **Open report**, and **Review boundaries** on a finished
run. Every option of `split` and `categorize` (alongside **Clean** options, **Resume
scope**, and **Keep** settings) is set in the app's Settings window, and the **Work
folder** setting, where every run goes, must name a folder before any tape runs. The app
also offers standalone stage actions (`analyze`, `cut`, `clean`, `categorize`, `replan`,
`compare`, `compare-audio`, and `keep`), plus **Library / Re-date**, **Doctor**, and
**Setup models**.

<!-- prose: ignore[docs-path] shipped README screenshot -->
![Camsplit macOS Dock app showing a finished tape run](docs/camsplit-dock.webp)

Install it with the interpreter that holds camsplit's dependencies (the virtual
environment *Install* below makes), from the clone's root folder:

```bash
python dock/dock.py --mode install-app
```

That builds the app from its Swift source, draws its icon, signs it, and installs
`~/Applications/Camsplit.app`; it needs Xcode's command-line tools, Inkscape for the
icon, and a code-signing identity. Install again after moving the clone, since the
app runs `dock/dock.py` by its path. [dock/dock.md](dock/dock.md) covers the rest: what
a drop runs, every setting, the history, and removing the app. The app is the dock
kit's, vendored whole at `dock_kit/` with the libraries it builds and signs the app
through; [dock_kit/dock_kit_app.md](dock_kit/dock_kit_app.md) covers the app itself.

## Review boundaries

From any finished tape in **Camsplit**, click **Review boundaries** (or run
`python dock/dock.py review --item <tape>` with the work folder in the settings argv) to pop
open the interactive boundary review page in your browser on a local loopback server,
pre-loaded with that tape's run and video path. You can inspect the before and after frames of each kept and
rejected boundary, toggle or delete false cuts, promote rejected ones, save `plan.json`,
re-cut clips, run `clean`, `categorize`, `replan`, `compare`, and `keep`, and switch to
the **Library / Re-date** tab to re-date clips (`recategorize`) and build chronological
compilations (`compile`), all without installing a second macOS app or Dock icon.

<!-- prose: ignore[docs-path] shipped README screenshot -->
![Camsplit Review loopback boundary editor showing planned clips and cut controls](docs/camsplit-review.webp)

<!-- prose: ignore[docs-path] shipped README screenshot -->
![Camsplit HTML report showing the clips table and boundary thumbnail](docs/camsplit-report.webp)

## Requirements

- Python 3.12 or newer, the release `requires-python` names in `pyproject.toml`.
- `ffmpeg` and `ffprobe` on `PATH`, and `tesseract` as well for `analyze`, `split`, and
  `categorize`; a missing one is named, with exit 2. `synth`, `cut`, `split`, `clean`
  (unless `--no-audio`), and `compile` encode with `ffmpeg`'s `libx264` and `aac`
  encoders, and a picture `compare` with its `libx264`, so the `ffmpeg` build must carry
  both.
- For `categorize`'s local Whisper transcript, `whisper-cli` on `PATH` (`brew install
  whisper.cpp` puts it there) and two model files, `ggml-large-v3-turbo.bin` and
  `ggml-silero-v6.2.0.bin`, in camsplit's models folder, whose exact path `categorize
  --help` prints; `--whisper-model` and `--vad-model` name copies kept elsewhere.
  No camsplit command downloads a model; the macOS app's **Setup models** action does.
  Without them the transcript is left out, each text
  record saying what is missing; `--transcript` requires it and `--no-transcript` turns
  it off. [camsplit.md](camsplit.md), *Prerequisites*, has the steps.
- For `categorize`'s local scene caption, `ollama` on `PATH` (`brew install ollama` puts
  it there) and a vision model, `qwen2.5vl:3b` unless `--caption-model` names another
  that supports a context of 8,192 tokens, pulled into the `ollama` folder of camsplit's
  models folder (`--ollama-models` names another). camsplit starts its own Ollama server
  on the loopback address for each run, with hosted models turned off, and stops it
  after; a hosted model name is refused. Without Ollama or the model the caption is left
  out, each text record saying what is missing; `--scene` requires it and `--no-scene`
  turns it off. [camsplit.md](camsplit.md), *Prerequisites*, has the steps.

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
[live_pid_guard/live_pid_guard.md](live_pid_guard/live_pid_guard.md). The Dock app
imports the dock kit and the libraries it runs on, each vendored the same way, and finds
them through `camsplit_project/`, which reads their folders from `[tool.camsplit]
shared_libraries` in `pyproject.toml`.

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
and the clips, and prints `OK <tape> -> <clean folder> (<n> clips)` (or `<clips folder>`
with `--no-clean`). To check the plan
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
reviewed boundary list beside it, `categorize --no-transcript --no-scene` sorts the
clips by their dates, needing neither Whisper nor Ollama, and `compare` renders the
cleanup filters on an aged copy of the tape, picture and sound.
[samples/clean.md](samples/clean.md) carries on from it, running `clean` over aged
copies of the clips; [samples/recategorize.md](samples/recategorize.md) and
[samples/compile.md](samples/compile.md) carry on from the categorized clips to re-date
and compile them.

## Tests

Install the `test` extra into the same venv, which adds the test-only libraries:
Hypothesis and the `mypy` type checker.

```bash
pip install '.[test]'
```

The root's `test_camsplit.py` runs camsplit's whole suite, every test file in `tests/`
folded into one run. The Dock app's folder, the review app's `app/` and `app/cs_app/`,
`camsplit_project/`, and each vendored library's folder each have one test file named
after the folder, which runs that folder's whole suite. This loop, run from the clone's root folder, runs every one of
them and lists any that failed:

```bash
failed=""
for suite in test_camsplit.py */test_*.py app/cs_app/test_cs_app.py; do
  folder="$(basename "$(dirname "$suite")")"
  # tests/ is folded into test_camsplit.py; each other folder runs its own suite.
  [ "$suite" = test_camsplit.py ] || [ "${suite##*/}" = "test_$folder.py" ] || continue
  python "$suite" || failed="$failed $suite"
done
echo "failed:${failed:- none}"
```

Each Swift package has a test suite of its own, which `swift test` runs from
`dock_kit/app/`, `page_app_kit/`, `page_app_kit/app/`, and `menubar_kit/swift/` with
Xcode's command-line tools installed. The review page's own suites need Node.js:

```bash
node --test app/web/tests/*.test.mjs
```

The unit suites fake every program on `PATH`. The live suites, which render synthetic
tapes and run the real `ffmpeg`, `ffprobe`, and `tesseract`, skip when the programs they
need are missing. No suite reads a tape of yours or writes outside a temporary folder.

No unit suite reaches an Ollama server: the server's suite starts a fake `ollama` on its
own `PATH`, the client's suite answers from a loopback test double, and the caption and
run suites replace both. The live caption suite, `tests/test_cs_scene_live.py`, starts
camsplit's own server over the models folder named by `CAMSPLIT_OLLAMA_MODELS`, else
camsplit's default Ollama models folder, and captions one synthetic clip; it skips,
saying why, without `ffmpeg`, `ollama`, or the pulled model, and its first request loads
the model, which takes about a minute.

To type-check, run `mypy` from the clone's root folder, with the `test` extra installed,
on camsplit's own code, the Dock app, and the review backend; it follows their imports into the libraries
they use:

```bash
mypy camsplit.py test_camsplit.py src tests dock camsplit_project app
```

`pyproject.toml` carries its settings, including the library folders it needs on its
path. A bare `mypy .` stops at once: several of the vendored libraries ship a test
module of the same name, which mypy refuses as duplicates in one run.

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
