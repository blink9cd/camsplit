# camsplit.py

`camsplit.py` splits a long home-video tape into standalone clips at every camera stop,
using no network: the one connection it makes is to an Ollama server it starts itself on this machine's loopback address, with hosted models turned off, to caption clips. Its
commands are `synth`, which writes the synthetic test tapes every stage is checked
against; `analyze`, which finds every recording boundary on a tape and writes the plan to
cut it by, with a review page; `replan`, which decides again from a run's saved signals;
`reclock`, which re-runs stamp location and clock reading on a tape's saved signals;
`cut`, which encodes one clip per recording a plan names; `split`, which runs `analyze`,
`cut`, and `clean` (unless `--no-clean`) on each tape; `evaluate`, which scores a plan against your own hand-made
split of the same tape, a reviewed boundary list for it, or both; `categorize`, which
sorts the cut clips into dated and undated folders by their date stamp and writes a text
record beside each; `compare`, which renders an excerpt of a clip before and after each
candidate cleanup filter, so the filters can be chosen by eye; `clean`, which cleans
every clip of a clips folder into a new folder beside it; `recategorize`, which re-dates
and reorganizes clips in an existing categorized folder; `compile`, which merges dated
clips into chronological day, month, and year MP4 videos; and `keep`, which copies chosen
outputs out of a work area without overwriting and marks the work area ready for
retirement.

## Prerequisites

The Python release `requires-python` names in the `pyproject.toml` beside this file, and
its pinned `[project].dependencies`: PySceneDetect (the hard-cut detector), OpenCV (its
video backend, which also draws the synthetic date stamp), numpy, platformdirs (where
`categorize` finds its models folder), and PySceneDetect's own requirements. The suites also need the pinned test extra, Hypothesis. The pins and the
license of each live in `pyproject.toml`, the one place they are kept.

The commands also need `ffmpeg` and `ffprobe` on `PATH`, and `analyze` and `split` need
`tesseract` as well, as does `categorize`; `cs_proc.require_tool` names a missing one
and exits 2. `synth`, `cut`, `split`, `clean` (unless `--no-audio`), and `compile`
encode with `ffmpeg`'s `libx264` and `aac` encoders, and a `compare` picture run with
its `libx264` (a `compare --audio` run encodes no picture).

`categorize` also makes a local Whisper transcript of each clip when `whisper-cli` and two
model files are installed. When one is missing, each clip's text record says which and
where it goes, and the run goes on; `--transcript` instead requires all three, and
`--no-transcript` turns the transcript off. No Python dependency is added for it.

- **whisper.cpp** installs with `brew install whisper.cpp`, which puts `whisper-cli` on
  `PATH`.
- **The models** are the upstream `ggml-large-v3-turbo.bin` (the Whisper model) and
  `ggml-silero-v6.2.0.bin` (the voice activity model, which keeps tape hiss from being
  transcribed as words). Place or link both into the models folder, the `models` folder
  of camsplit's user data folder (`cs_transcribe.models_folder`; `categorize --help` prints
  the exact path for your machine). To link a copy you already have, with each
  `<existing copy>` the file's real path:

  ```bash
  mkdir -p "<models folder>"
  ln -s "<existing copy>/ggml-large-v3-turbo.bin" "<models folder>/ggml-large-v3-turbo.bin"
  ln -s "<existing copy>/ggml-silero-v6.2.0.bin" "<models folder>/ggml-silero-v6.2.0.bin"
  ```

  A model kept elsewhere is named with `--whisper-model` and `--vad-model` instead.
`categorize` also captions each clip in one sentence with a local vision model, which
needs Ollama and a model pulled into the folder camsplit's own Ollama server reads. When
either is missing each clip's text record says which, and the run goes on; `--scene`
requires them, and `--no-scene` turns the caption off.

- **Ollama** installs with `brew install ollama`, which puts `ollama` on `PATH`.
  camsplit starts its own `ollama serve` for each run, on a free port of the loopback
  address, with `OLLAMA_NO_CLOUD=1` so no hosted model can be reached, and stops it when
  the run ends; it never uses a server you started yourself.
- **The model** is `qwen2.5vl:3b` unless `--caption-model` names another local vision
  model. camsplit asks the server for a context of 8,192 tokens (Ollama's `num_ctx`),
  since the five frames each caption reads take about 5,500, so another model must
  support that context. A name Ollama runs on its hosted service (ending `-cloud`, or
  holding `:cloud`) is refused with exit 2.
- **The Ollama models folder** is the `ollama` folder inside the models folder above
  (`--ollama-models` names another). To use the models you already pulled, link it to
  the folder they are in, with `<your Ollama models folder>` its real path:

  ```bash
  ln -s "<your Ollama models folder>" "<models folder>/ollama"
  ```

  To pull the model into it instead, run `ollama pull qwen2.5vl:3b` against a server
  started with `OLLAMA_MODELS` set to that folder.
- **No camsplit command downloads a model.** Only the macOS apps' **Setup Models** action
  does (`dock/dock.md`, `app/app.md`). A missing Whisper model leaves the transcript
  out, and a missing caption model the caption, each text record naming the file and
  where it goes; under `--transcript` or `--scene` the missing one stops `categorize`
  with exit 2 before any clip is read.

## Work area

camsplit works in an **area**: a folder holding an `inputs` folder with the tapes, and a
`work` folder it creates beside it. The area is the parent of the nearest folder named
`inputs` above a tape, and every output of a tape goes under `work/<slug>/run-NN/` there
(see *analyze* for the slug), or under `--work` when it is given. `analyze` records each
run's regenerable `.scratch` and `thumbs` folders in `<work>/.scratch-caches`, and `keep`
writes `<work>/.scratch-done` after copying chosen outputs out:

```text
<area>/
  inputs/                   the tapes, and any hand-split folders; only ever read
    tape.mp4
    hand/                   your own clips of tape.mp4, for evaluate --hand-dir
  reviewed/                 reviewed boundary lists, for evaluate --truth
    tape.boundaries.json
  work/
    tape/
      run-01/               one analyze (or split) of tape.mp4
        plan.json           the decision, which may be edited before cut
        report.html         the review page, with thumbs/ beside it
        thumbs/
        .scratch/clock/     the frames the date stamp was found and read in
        clips/              what cut (or split) encoded, with splits.csv beside it
        clean/              what clean made from clips/, with clean.json (see clean)
        splits.csv
        evaluate.json       what evaluate scored, when it was run
      run-02/               the next run of the same tape
      compare/              what compare rendered from tape.mp4 (see compare)
    categorized/            what categorize made, from the clips of any tape
      run-01/               by_year/, undated/, and categorize.json
```

The `inputs` folder name is only a default-location convention, not a requirement. When
`analyze` or `split` is given `--input-dir DIR` outside an `inputs` folder and `--work` is
omitted, the default work folder is derived from `DIR`: the scratch work area for `DIR`'s
name when configured, or a sibling `<DIR>-work` folder otherwise. Every work folder receives
a hidden `.camsplit-work` marker at its root so recursive folder discovery skips it, and
`--work` is refused inside any `--input-dir` tree as well as inside any `inputs` ancestor or
tape parent folder.

Two rules hold everywhere. **Inputs are only read**: no code path opens a tape or a hand
clip for writing, or moves, renames, or deletes one, and each run fingerprints its inputs
before and after and fails (exit 1) when one changed. **camsplit never overwrites and
never deletes**: a name already in use takes the next free number (`run-02`, `clips-2`,
`splits-2.csv`, `evaluate-2.json`, `compare-2`), and a file another program claims
mid-run is never replaced. The only files camsplit removes are its own temporary files.
So `.scratch/`,
which is kept for inspection, and every old run folder stay until you remove them
by hand.

## Usage

```bash
python camsplit.py --version
python camsplit.py --help
python camsplit.py synth --out demo.mp4
python camsplit.py analyze --input area/inputs/tape.mp4
python camsplit.py analyze --input-dir tapes/1998 --recursive
python camsplit.py replan --signals area/work/tape/run-01/signals.json --work area/work
python camsplit.py reclock --input area/inputs/tape.mp4 --signals area/work/tape/run-01/signals.json --work area/work
python camsplit.py cut --input area/inputs/tape.mp4 --plan area/work/tape/run-01/plan.json
python camsplit.py split --input area/inputs/tape.mp4
python camsplit.py split --input-dir tapes/1998 --recursive
python camsplit.py evaluate --input area/inputs/tape.mp4 --hand-dir area/inputs/hand --plan area/work/tape/run-01/plan.json
python camsplit.py evaluate --input area/inputs/tape.mp4 --truth area/reviewed/tape.boundaries.json --plan area/work/tape/run-01/plan.json
python camsplit.py categorize --clips-dir area/work/tape/run-01/clips
python camsplit.py recategorize --categorized-dir area/work/categorized/run-01 --dry-run
python camsplit.py compile --categorized-dir area/work/categorized/run-01
python camsplit.py compare --input area/inputs/tape.mp4 --start 60 --seconds 10
python camsplit.py clean --clips-dir area/work/tape/run-01/clips
python camsplit.py keep --work area/work --from categorized/run-01 --dest keepers
```

Every argument is a named option, and `--help` shows each optional argument's default.
`COMMAND` names a subcommand, the way `git log` does. The `--help` output:

```text
usage: camsplit.py [-h] [--version] COMMAND ...

Split a long home-video tape into standalone clips.

positional arguments:
  COMMAND
    synth       write a synthetic test tape and its .truth.json
    analyze     find each tape's recordings; write its plan.json and
                report.html
    replan      decide again from a run's signals.json; write a new plan.json
    cut         encode one clip per planned recording; write splits.csv
    split       analyze each tape, cut it into clips, and clean them
    evaluate    score a plan against hand-split clips, a reviewed list, or
                both
    categorize  sort clips into dated and undated folders by their date stamp
    compare     render a clip's excerpt before and after each cleanup filter
    clean         clean every clip of a clips folder into a new clean folder
                  beside it
    compile       compile categorized clips into day, month, and year MP4
                  videos
    keep          copy chosen work outputs into a destination folder and
                  retire the work area
    recategorize  re-date and reorganize clips in an existing categorized run
                  folder
    reclock       re-run stamp location and clock reading on a tape's saved
                  signals.json

options:
  -h, --help    show this help message and exit
  --version     show program's version number and exit

Run `camsplit.py COMMAND --help` for a command's own options. Prerequisites:
the Python release that requires-python names and the pinned
[project].dependencies, both in the pyproject.toml beside this file, and
ffmpeg, ffprobe, and tesseract on PATH.
```

## synth

`synth` renders a recipe (a list of segments) into an H.264 tape with AAC audio, and
writes beside it the exact ground truth, the tape's name with the suffix `.truth.json`:
which spans are clips, where every boundary lies, which cut a continuous clock rejects,
and which junk is trimmed. A segment is recorded video (`rec`, with a camcorder date
stamp burned in, starting at its `epoch`) or field junk (`snow`, `blue`, `black`). The
truth's JSON shape and the rules that derive it are in the docstring of
`src/cs_synth.py`. Each truth segment also carries `first_frame` and `frames`, its exact
place on the frame grid, and the audio is cut on that same grid, so every rendered frame
reaches the tape.

It never overwrites anything. It refuses, with exit 2 before `ffmpeg` is looked up, an
`--out` with no suffix (the suffix names the container), an `--out` whose folder does not
exist or is not a folder (it is never created: make it first), an odd width or height
(the encoder's `yuv420p` cannot take one), a width or height over 8192, a `--recipe`
longer than 86400 s (24 hours) in all or in any one segment, a negative `--seed`, and a
tape or truth file that already exists.
Both files are finished under temporary names and published as every output is (see
*Folders*), so a name another program claimed while the tape encoded is refused, not
replaced. The truth is published first, so no tape ever lacks its truth. If the tape's
own publish then fails, the truth file can be left behind, and it blocks that `--out`
until you remove it.

`--recipe` takes a JSON list such as
`[{"kind": "rec", "seconds": 6, "epoch": "1997-06-14T15:41:07", "pattern": 0},
{"kind": "snow", "seconds": 2}]`. `epoch` is required for `rec` and refused for junk;
`pattern` (default 0) picks one of five color palettes. Omitted, the built-in demo
recipe `cs_synth.DEFAULT_RECIPE` is used: 26.7 s holding four clips, a blue gap, one
rejected cut, and one short clip. The `synth --help` output:

```text
usage: camsplit.py synth [-h] --out OUT [--recipe RECIPE] [--width WIDTH]
                         [--height HEIGHT] [--seed SEED]

Write a synthetic tape with a burned-in date stamp, and beside it the ground
truth (OUT with the suffix .truth.json). Refuses an existing file.

options:
  -h, --help       show this help message and exit
  --out OUT        the tape to write (.mp4)
  --recipe RECIPE  a JSON list of segments, each {kind, seconds, epoch,
                   pattern}, at most 86400 s in all; omitted, the built-in
                   demo recipe (default: None)
  --width WIDTH    frame width, even, at most 8192 (default: 720)
  --height HEIGHT  frame height, even, at most 8192 (default: 480)
  --seed SEED      seed for snow and noise, a whole number of 0 or more
                   (default: 7)

Prerequisites: ffmpeg on PATH, built with libx264 and the aac encoder; synth
exits 2 naming it when it is missing.
```

## analyze

`analyze` runs every detector over each `--input` tape (and every video tape discovered in
each `--input-dir` folder, descending into subfolders with `--recursive`) and decides where
its recordings begin and end: the junk fields (snow, blue, gray, black) between recordings, the
hard cuts PySceneDetect finds, and the burned-in date stamp, read by its own glyphs with
templates `tesseract` labels (see *Scratch folder*). It writes each tape's results to a new
run folder, `WORK/<slug>/run-NN/`, where `<slug>` is the tape's file name without its suffix
(for `--input` and top-level `--input-dir` tapes) or its path relative to `--input-dir`
without its suffix (for subfolder tapes under `--recursive`), lowercased, with every run of
other characters made one underscore (`Family Tape 1.mp4` is `family_tape_1`, and
`tape1.mp4` under `<dir>/1998/summer/` is `1998_summer_tape1`), and `NN` is the next free number. When two
tapes in the same invocation fold to the same base slug, a deterministic 6-character hex hash
is appended to each colliding slug so their runs never interleave:

- `signals.json`, every signal the decision was made from (see *Signals file*), so
  `replan` can decide again without reading the tape. It is written before the
  decision, so a run that fails there still leaves it.
- `plan.json`, the decision (see *Plan file*), which `cut` applies and which may be
  edited by hand first. Its `settings` record every option the run used.
- `report.html` and `thumbs/`, the review page (see *Folders*).
- `.scratch/clock/`, `clock.log` from the stamp reader (plus raw stamp crops when
  `--keep-clock-scratch` is passed; see *Scratch folder*).

`WORK` is `--work` when given, otherwise the `work` folder beside the nearest `inputs`
folder above the tape (or the configured scratch work folder), and for `--input-dir DIR`
outside an `inputs` folder the scratch work folder for `DIR`'s name or a sibling
`<DIR>-work` folder. A bare `--input` tape under no `inputs` folder needs `--work`. A work
folder inside an input folder or inside any `--input-dir` tree is refused, and every tape's
work folder is checked, and every program looked up, before any tape is read, so a usage
error (exit 2) touches nothing.

Folder discovery (`--input-dir`, repeatable and combinable with `--input`) matches every
regular video file in `VIDEO_SUFFIXES` (any case), sorted by path. It skips hidden files
and hidden folders, `.part` files (including `.part.mp4`), symlinked folders, symlinked
files whose target lies outside the `--input-dir` root, and camsplit's own output folders
(any directory holding `.camsplit-work`, `plan.json`, `signals.json`, or `splits.csv`).
An `--input-dir` that is missing, not a folder, or holds no video tapes exits 2 naming it
before any tape is read; `--recursive` without `--input-dir` is also exit 2.

A tape named `.mp4`, in any case, is read as MP4 whatever its content says, so a `.mp4`
that is really another container fails to open; any other tape is read as its
content's format, within the demuxer whitelist (see *Folders*).

The tapes are only read. Each is fingerprinted (size, modification time, SHA-256) before
any stage runs and again after the last; a tape that changed fails. A tape that fails,
whether unreadable, changed, or failed by a program it ran, prints
`FAIL <tape>: <reason>` and the next tape still runs; a run folder already made for it
is left as it is, with whatever was written. Each tape that passes prints
`OK <tape> -> <run folder> (<n> clips)`. The exit code is 0 when every tape passed and 1
when any failed.

Every rule threshold is an option, named for its `DecideConfig` (`src/cs_decide.py`) or
`JunkConfig` (`src/cs_junk.py`) field without the `_s` suffix (`min_gap_s` is
`--min-gap`); seconds unless the help says otherwise, luma and chroma on 0-255. Four
defaults (`--cut-merge`, `--junk-edge`, `--min-clip`, and `--snow-noise-weak`) were set
by a calibration on four of the owner's tapes; together they cut the boundaries on
those tapes from 270 to 177 without losing a matched hand cut. `--cut-threshold` is the cut detector's
sensitivity, PySceneDetect AdaptiveDetector's `adaptive_threshold`: how many times its
neighbors' average a frame's change must be to count as a cut. Lowering it finds
gentler transitions and many more false cuts, so the calibration kept 3.0; the plan's
`settings` record it as `cut_threshold`.

`--cut-detector` picks the rule. `scenedetect` is AdaptiveDetector as it ships: a frame's
change (its `content_val` against the frame before) over the mean of the two frames'
changes before it and the two after, at least `--cut-threshold` and at least 15. `pairs`,
the default, keeps that rule unchanged and adds one for a change that lands across two
frames, which AdaptiveDetector scores low because each half sits in the other's
denominator: two consecutive frames' summed change, over the mean of the two frames
before the first and the two after the second, at least `--cut-pair-threshold` and
summing to at least 15, is a cut at the frame of the larger half. A one-frame flash also
changes two frames in a row, into it and back out, so a pair is kept only when the frame
before the pair and the pair's second frame differ by at least the pair's larger half.
Across a real two-frame change that difference is about the sum of the two halves, so at
least the larger one; across a flash the picture returns, so it is small. Either rule's
cuts stay at least 8 frames apart, as AdaptiveDetector's do, counted in decoded frames
where AdaptiveDetector counts timestamps; the two counts agree on constant-frame-rate
video. Both come from one decode of the tape
(`src/cs_cuts.py`, with the rule itself in `src/cs_pair_rule.py`), and the plan's
`settings` record the pair threshold as `cut_pair_threshold`. The `analyze --help`
output:

```text
usage: camsplit.py analyze [-h] [--input INPUT] [--input-dir DIR]
                           [--recursive] [--resume] [--keep-clock-scratch]
                           [--work WORK] [--cut-detector {pairs,scenedetect}]
                           [--cut-threshold RATIO]
                           [--cut-pair-threshold RATIO] [--min-gap SECONDS]
                           [--jump-forward SECONDS] [--jump-backward SECONDS]
                           [--clock-window SECONDS]
                           [--stable-tolerance SECONDS] [--edge-cap SECONDS]
                           [--short-clip SECONDS] [--min-clip SECONDS]
                           [--junk-edge SECONDS] [--min-stable-span SECONDS]
                           [--cut-merge SECONDS] [--day-vote SECONDS]
                           [--fade-gap SECONDS] [--date-snap-floor SHARE]
                           [--revert-window SECONDS]
                           [--snow-stamp-readings COUNT]
                           [--glitch-support SECONDS]
                           [--flash-skip-share-max SHARE]
                           [--flash-hold-min VALUE]
                           [--motion-residual-max VALUE]
                           [--misread-digits COUNT] [--gap-hold-max VALUE]
                           [--gap-score-max VALUE] [--cut-hold-max VALUE]
                           [--cut-audio-step-min VALUE] [--min-year YEAR]
                           [--max-year YEAR] [--date-hold-max VALUE]
                           [--black-y-max VALUE] [--flat-std-max VALUE]
                           [--blue-u-min VALUE] [--gray-chroma-max VALUE]
                           [--snow-noise-strong VALUE]
                           [--snow-noise-weak VALUE]
                           [--hiss-flatness-min VALUE]
                           [--hiss-rms-db-min VALUE]
                           [--unstable-motion-min VALUE]

Find every recording boundary on each tape and write the plan to cut it by,
with a review page. Tapes are only read; a tape that fails is reported and the
rest still run.

options:
  -h, --help            show this help message and exit
  --input INPUT         a tape to analyze; repeat for more (default: [])
  --input-dir DIR       a folder of tapes to analyze; repeat for more
                        (default: [])
  --recursive           descend into subfolders of each --input-dir (default:
                        False)
  --resume              skip any tape that already has a completed run in the
                        work folder (default: False)
  --keep-clock-scratch  keep raw per-frame stamp crops in .scratch/clock
                        instead of using a local temp folder (saves gigabytes
                        on ExFAT drives when off) (default: False)
  --work WORK           the work folder; omitted, the work folder for the
                        tape's area or --input-dir (default: None)
  --cut-detector {pairs,scenedetect}
                        the hard-cut detector (default: pairs)
  --cut-threshold RATIO
                        the cut detector's sensitivity: lower finds more cuts,
                        and more false ones (default: 3.0)
  --cut-pair-threshold RATIO
                        the pairs detector's sensitivity to a change split
                        over two frames (default: 6.0)

decision thresholds:
  --min-gap SECONDS     the shortest junk run between recordings that is a gap
                        (default: 0.3)
  --jump-forward SECONDS
                        a forward clock jump past this marks a new recording
                        (default: 2.0)
  --jump-backward SECONDS
                        a backward clock jump past this marks a new recording
                        (default: 1.0)
  --clock-window SECONDS
                        how far either side of a cut its clock jump is looked
                        for (default: 3.0)
  --stable-tolerance SECONDS
                        how far two readings may drift and still tick on
                        together (default: 1.5)
  --edge-cap SECONDS    the most unstable picture trimmed off a clip's end
                        (default: 1.5)
  --short-clip SECONDS  a clip shorter than this is flagged short (default:
                        2.0)
  --min-clip SECONDS    a clip shorter than this is dropped and listed in the
                        report; 0 drops none (default: 1.0)
  --junk-edge SECONDS   a cut this close to a junk run is that run's own edge
                        (default: 1.0)
  --min-stable-span SECONDS
                        a stable clock run shorter than this may be a misread
                        (default: 1.0)
  --cut-merge SECONDS   cut candidates at most this far apart are one cut
                        (default: 1.0)
  --day-vote SECONDS    the dates read this far either side of a reading vote
                        on its date (default: 20.0)
  --fade-gap SECONDS    a black gap shorter than this that the clock ticks on
                        through is a fade, not a gap; 0 turns it off (default:
                        3.0)
  --date-snap-floor SHARE
                        a share of the cut thresholds: a date boundary moves
                        to the strongest change between its readings that
                        reaches it; 0 keeps it midway (default: 0.7)
  --revert-window SECONDS
                        a date or clock stamp that changes back within this,
                        with no cut or gap (nor, for a date, kept clock
                        change) between, is a misread and both its boundaries
                        are rejected; 0 turns it off (default: 60.0)
  --snow-stamp-readings COUNT
                        a snow gap with at least this many dates read in it is
                        picture, not a gap, unless the stamp changes across
                        it; 0 turns it off (default: 1)
  --glitch-support SECONDS
                        a cut made only of junk runs under --min-gap is kept
                        only with a detector's cut this near one of them; 0
                        keeps every one (default: 1.0)
  --flash-skip-share-max SHARE
                        a pairs cut only the single-frame rule gives, whose
                        pair's skip score is under this share of its larger
                        half, is a flash when the picture holds (--flash-hold-
                        min); 0 turns the rule off (default: 0.885)
  --flash-hold-min VALUE
                        a correlation: such a cut is a flash, and dropped,
                        when the frame 3 before it correlates over this with
                        each of the 5 frames after that (default: 0.734)
  --motion-residual-max VALUE
                        a pairs cut whose flow-compensated step residual is at
                        or below this is motion, not a camera stop, and is
                        dropped; 0 or less turns the rule off (default: 0.8)
  --misread-digits COUNT
                        a clock jump no cut claims whose reading after differs
                        from the one before, carried on by the tape time
                        within 1 s, in at least 1 and at most this many date,
                        hour, and minute digits, at a minute rollover or a
                        whole number of days off, is a misread and is
                        rejected; 0 or less turns it off (default: 1)
  --gap-hold-max VALUE  a gap whose peak-score frame's picture hold is over
                        this and peak score is under --gap-score-max is
                        picture, not a gap, and is rejected; 0 or less, or 1
                        or more, turns the rule off (default: 0.4)
  --gap-score-max VALUE
                        the peak content score a gap must stay under for
                        --gap-hold-max to reject it; 0 or less turns the rule
                        off (default: 26.0)
  --cut-hold-max VALUE  an unconfirmed cut whose peak-score frame's picture
                        hold is over this is rejected when a high-score frame
                        lies within 5 s or its audio spectral step is under
                        --cut-audio-step-min; 0 or less, or 1 or more, turns
                        the rule off (default: 0.7)
  --cut-audio-step-min VALUE
                        the audio spectral step (cosine distance) an
                        unconfirmed cut with picture hold over --cut-hold-max
                        must reach to survive on audio alone; 0 or less turns
                        the audio check off (default: 0.06)
  --min-year YEAR       earliest plausible stamp year; 0 or less turns the
                        lower bound off (default: 1975)
  --max-year YEAR       latest plausible stamp year; 0 uses the current year,
                        negative turns the upper bound off (default: 0)
  --date-hold-max VALUE
                        a date-only boundary whose picture hold at the
                        boundary is over this is rejected as an OCR flicker; 0
                        or less, or 1 or more, turns the rule off (default:
                        0.6)

junk thresholds:
  --black-y-max VALUE   the highest mean luma a black field has (default:
                        36.0)
  --flat-std-max VALUE  the most luma spread a flat (generated) field has
                        (default: 10.0)
  --blue-u-min VALUE    the least mean U chroma a blue field has (default:
                        160.0)
  --gray-chroma-max VALUE
                        how far U and V chroma may sit from neutral 128 for a
                        flat field to count as gray; 0 or less turns the rule
                        off (default: 12.0)
  --snow-noise-strong VALUE
                        noise at or past this is snow whatever the audio
                        (default: 30.0)
  --snow-noise-weak VALUE
                        noise at or past this is snow when the audio is hiss
                        (default: 22.0)
  --hiss-flatness-min VALUE
                        the least spectral flatness of tape hiss (default:
                        0.35)
  --hiss-rms-db-min VALUE
                        the least loudness of tape hiss, in dB (default:
                        -40.0)
  --unstable-motion-min VALUE
                        frame-to-frame change at or past this is unstable
                        picture (default: 60.0)

Prerequisites: ffmpeg, ffprobe, and tesseract on PATH; analyze exits 2 naming
a missing one before any tape is read. Each tape's results go to a new
WORK/<slug>/run-NN folder: signals.json (for replan), plan.json, and
report.html with its thumbs.
```

## replan

`replan` runs the decision step alone, on the `--signals` file an `analyze` run saved, so
a change to the decision rules or their thresholds is measured in seconds rather than by
analyzing the tape again. It takes `analyze`'s decision thresholds (the same options,
with the same defaults) and never reads the tape, so it needs no program on `PATH`. The
plan goes to the next free run folder `WORK/<slug>/run-NN/` under the required `--work`
folder, `<slug>` being the one the signals file records, so pointing it at the work
folder `analyze` used puts the new run beside the old one; nothing is overwritten. A
work folder inside an input folder, or the signals file's own run folder, is refused.

The plan is the one `analyze` would have written for the same signals and thresholds,
with one more key in its `settings`: `replanned_from`, the signals file named by its run
folder and file name only (`<run-NN>/signals.json`), as the plan names its tape. Its
`settings` keep the junk and cut-detector settings the signals file records, since those
made the signals, and its `tool_version` is the replanning camsplit's. No `report.html`
is written, because the report's frames are cut from the tape; `evaluate --plan` scores
the new plan as it does any other. It prints the new run folder and exits 0. A missing,
unreadable, or malformed signals file, or one of another `schema` or `kind`, exits 2
naming the file and, for a bad field, the field (`src/cs_replan.py`). The
`replan --help` output:

```text
usage: camsplit.py replan [-h] --signals SIGNALS --work WORK
                          [--min-gap SECONDS] [--jump-forward SECONDS]
                          [--jump-backward SECONDS] [--clock-window SECONDS]
                          [--stable-tolerance SECONDS] [--edge-cap SECONDS]
                          [--short-clip SECONDS] [--min-clip SECONDS]
                          [--junk-edge SECONDS] [--min-stable-span SECONDS]
                          [--cut-merge SECONDS] [--day-vote SECONDS]
                          [--fade-gap SECONDS] [--date-snap-floor SHARE]
                          [--revert-window SECONDS]
                          [--snow-stamp-readings COUNT]
                          [--glitch-support SECONDS]
                          [--flash-skip-share-max SHARE]
                          [--flash-hold-min VALUE]
                          [--motion-residual-max VALUE]
                          [--misread-digits COUNT] [--gap-hold-max VALUE]
                          [--gap-score-max VALUE] [--cut-hold-max VALUE]
                          [--cut-audio-step-min VALUE] [--min-year YEAR]
                          [--max-year YEAR] [--date-hold-max VALUE]

Run only the decision step again, on the signals an analyze run saved, and
write the plan to a new run folder. The tape is never read.

options:
  -h, --help            show this help message and exit
  --signals SIGNALS     the signals.json to decide from
  --work WORK           the work folder to write the run to

decision thresholds:
  --min-gap SECONDS     the shortest junk run between recordings that is a gap
                        (default: 0.3)
  --jump-forward SECONDS
                        a forward clock jump past this marks a new recording
                        (default: 2.0)
  --jump-backward SECONDS
                        a backward clock jump past this marks a new recording
                        (default: 1.0)
  --clock-window SECONDS
                        how far either side of a cut its clock jump is looked
                        for (default: 3.0)
  --stable-tolerance SECONDS
                        how far two readings may drift and still tick on
                        together (default: 1.5)
  --edge-cap SECONDS    the most unstable picture trimmed off a clip's end
                        (default: 1.5)
  --short-clip SECONDS  a clip shorter than this is flagged short (default:
                        2.0)
  --min-clip SECONDS    a clip shorter than this is dropped and listed in the
                        report; 0 drops none (default: 1.0)
  --junk-edge SECONDS   a cut this close to a junk run is that run's own edge
                        (default: 1.0)
  --min-stable-span SECONDS
                        a stable clock run shorter than this may be a misread
                        (default: 1.0)
  --cut-merge SECONDS   cut candidates at most this far apart are one cut
                        (default: 1.0)
  --day-vote SECONDS    the dates read this far either side of a reading vote
                        on its date (default: 20.0)
  --fade-gap SECONDS    a black gap shorter than this that the clock ticks on
                        through is a fade, not a gap; 0 turns it off (default:
                        3.0)
  --date-snap-floor SHARE
                        a share of the cut thresholds: a date boundary moves
                        to the strongest change between its readings that
                        reaches it; 0 keeps it midway (default: 0.7)
  --revert-window SECONDS
                        a date or clock stamp that changes back within this,
                        with no cut or gap (nor, for a date, kept clock
                        change) between, is a misread and both its boundaries
                        are rejected; 0 turns it off (default: 60.0)
  --snow-stamp-readings COUNT
                        a snow gap with at least this many dates read in it is
                        picture, not a gap, unless the stamp changes across
                        it; 0 turns it off (default: 1)
  --glitch-support SECONDS
                        a cut made only of junk runs under --min-gap is kept
                        only with a detector's cut this near one of them; 0
                        keeps every one (default: 1.0)
  --flash-skip-share-max SHARE
                        a pairs cut only the single-frame rule gives, whose
                        pair's skip score is under this share of its larger
                        half, is a flash when the picture holds (--flash-hold-
                        min); 0 turns the rule off (default: 0.885)
  --flash-hold-min VALUE
                        a correlation: such a cut is a flash, and dropped,
                        when the frame 3 before it correlates over this with
                        each of the 5 frames after that (default: 0.734)
  --motion-residual-max VALUE
                        a pairs cut whose flow-compensated step residual is at
                        or below this is motion, not a camera stop, and is
                        dropped; 0 or less turns the rule off (default: 0.8)
  --misread-digits COUNT
                        a clock jump no cut claims whose reading after differs
                        from the one before, carried on by the tape time
                        within 1 s, in at least 1 and at most this many date,
                        hour, and minute digits, at a minute rollover or a
                        whole number of days off, is a misread and is
                        rejected; 0 or less turns it off (default: 1)
  --gap-hold-max VALUE  a gap whose peak-score frame's picture hold is over
                        this and peak score is under --gap-score-max is
                        picture, not a gap, and is rejected; 0 or less, or 1
                        or more, turns the rule off (default: 0.4)
  --gap-score-max VALUE
                        the peak content score a gap must stay under for
                        --gap-hold-max to reject it; 0 or less turns the rule
                        off (default: 26.0)
  --cut-hold-max VALUE  an unconfirmed cut whose peak-score frame's picture
                        hold is over this is rejected when a high-score frame
                        lies within 5 s or its audio spectral step is under
                        --cut-audio-step-min; 0 or less, or 1 or more, turns
                        the rule off (default: 0.7)
  --cut-audio-step-min VALUE
                        the audio spectral step (cosine distance) an
                        unconfirmed cut with picture hold over --cut-hold-max
                        must reach to survive on audio alone; 0 or less turns
                        the audio check off (default: 0.06)
  --min-year YEAR       earliest plausible stamp year; 0 or less turns the
                        lower bound off (default: 1975)
  --max-year YEAR       latest plausible stamp year; 0 uses the current year,
                        negative turns the upper bound off (default: 0)
  --date-hold-max VALUE
                        a date-only boundary whose picture hold at the
                        boundary is over this is rejected as an OCR flicker; 0
                        or less, or 1 or more, turns the rule off (default:
                        0.6)

Prerequisites: none beyond Python; replan reads only the signals.json an
analyze run wrote, never the tape. The plan goes to a new WORK/<slug>/run-NN
folder, with no report.html: the report's thumbnails need the tape.
```

## reclock

`reclock` re-runs only the stamp-location and clock-reading stages on `--input` using an
existing `--signals` file, preserving the saved `junk`, `cuts`, `frames`, `duration`, and
`step` signals without re-running picture or audio extraction (`src/cs_reclock.py`). It
checks that `--input` matches the saved tape fingerprint before and after the run, writes a
new `signals.json` (with `reclocked_from` in its `settings`) and `plan.json` into the next
free `WORK/<slug>/run-NN` folder, and keeps only the clock log in `.scratch` unless
`--keep-clock-scratch` is given. It accepts `--input`, `--signals`, `--work`,
`--keep-clock-scratch`, and the same decision threshold options as `replan`.

## recategorize

`recategorize` re-dates and reorganizes clips in an existing `--categorized-dir` folder
(`categorized/run-NN`) without launching Whisper, Ollama, Tesseract, or `clean`
(`src/cs_recategorize.py`, `src/cs_recategorize_plan.py`, `src/cs_recategorize_cli.py`).
In-place runs write an atomic backup of `categorize.json` inside the `notes/` subfolder
(or `categorize.bak.json` when no `notes/` folder exists), move only changed `.mp4` and
`.txt` files, rewrite sidecar headers while preserving `Title text:`, `Scene:`, and
`Transcript:` lines verbatim, prune empty year folders, keep `categorize.json`
synchronized with disk paths, and persist merged overrides to `overrides.json` inside
`notes/` for future `categorize --resume` runs.

| Option | Required | Default | Purpose |
| --- | --- | --- | --- |
| `--categorized-dir` | yes | none | Existing `categorized/run-NN` folder containing `categorize.json` |
| `--overrides` | no | `None` | JSON file mapping raw clip filenames, compact tags (`T3-1 c31`), or on-disk names to verified dates or `{"undated": true}` |
| `--shift` | no | `[]` | Repeatable `<tape>[ cN\| cN..cM]:<+N\|-N>` year-shift rule (clamps Feb 29 to Feb 28 in non-leap years) |
| `--out-dir` | no | `None` | Write a separate categorized folder instead of updating in place |
| `--dry-run` | no | `False` | Preview `old -> new` paths without moving files or writing `categorize.json` |

## compile

`compile` merges dated clips from `--categorized-dir` into chronological day-long,
month-long, and/or year-long MP4 videos (`src/cs_compile.py`, `src/cs_compile_load.py`,
`src/cs_compile_cards.py`, `src/cs_compile_media.py`, `src/cs_compile_poster.py`,
`src/cs_compile_cli.py`). By default it emits `<out-dir>/by_day/<YYYY>/<YYYY-MM-DD>.mp4`
and `<out-dir>/by_year/<YYYY>.mp4` (`--group day+year`; `month` is opt-in via `--group
month` or `--group all`, writing `<out-dir>/by_month/<YYYY>/<YYYY-MM>.mp4`), inserts a
2-second date title card whenever the calendar date changes (`--overlay date-card`),
attaches a representative poster frame, and embeds MP4 chapter markers (disable with
`--no-chapters`). Outputs are written atomically into `--out-dir` (default
`<categorized-dir>/compilations`) alongside `compile.json`; undated clips are skipped
and recorded in `compile.json`.

| Option | Required | Default | Purpose |
| --- | --- | --- | --- |
| `--categorized-dir` | yes | none | Categorized output folder holding `categorize.json` and dated clips |
| `--group` | no | `day+year` | Compilations to emit: `day`, `month`, `year`, `day+year`, or `all` |
| `--year` | no | `[]` | Include only clips from this `YYYY` year (repeatable) |
| `--month` | no | `[]` | Include only clips from this `YYYY-MM` month (repeatable) |
| `--day` | no | `[]` | Include only clips from this `YYYY-MM-DD` calendar day (repeatable) |
| `--out-dir` | no | `<categorized-dir>/compilations` | Destination folder for compiled MP4s and `compile.json` |
| `--overlay` | no | `date-card` | Date presentation: `date-card` (2 s card on day changes), `corner-date` (3 s corner overlay), or `none` |
| `--no-chapters` | no | `False` | Omit embedded MP4 chapter markers |
| `--normalize` | no | `auto` | Stream handling: `auto` (stream-copy only if identical and `--overlay none`), `reencode`, or `copy` |
| `--crf` | no | `18` | x264 quality (`0` to `51`; lower is better) |
| `--preset` | no | `medium` | x264 speed preset (`ultrafast` to `placebo`) |
| `--audio-bitrate` | no | `192k` | AAC audio bitrate for normalized outputs (e.g. `192k`) |

## Signals file

`analyze` writes `signals.json` (`src/cs_signals.py`) into each run folder: the `Signals`
record `src/cs_decide.py` decides from (`src/cs_types.py`), whole, and what the plan
needs besides the decision. Every value reads back equal to what was written: a float is
written in its shortest exact form, and a frame score that is not a finite number is
written as `null` and read back as NaN, so the file is standard JSON. It is one compact
line, because the frame scores run to five values a frame; on the synthetic demo tape
it measured about 83 bytes a frame and 9.0 MB an hour of footage at 29.97 frames a
second, four fifths of it the frame scores (`hold` about 18 bytes a frame, `motion` about
5, since it is `null` except at the cut rule's candidates). The layout, spread out here:

```json
{
  "schema": 1,
  "kind": "camsplit-signals",
  "tool_version": "0.1.0",
  "tape": {"name": "<file name>", "size": 0, "duration": 0.0, "head_sha256": "<hex>"},
  "slug": "<slug>",
  "stamp_box": [40, 400, 220, 60],
  "settings": {"decide": {}, "junk": {}, "cut_detector": "pairs", "cut_threshold": 3.0, "cut_pair_threshold": 6.0},
  "signals": {
    "duration": 0.0,
    "step": 0.1,
    "junk": [{"t": 0.0, "kind": "snow"}, {"t": 0.1, "kind": null}],
    "cuts": [{"t": 0.0, "source": "pairs"}],
    "clock": [{"t": 0.0, "stamp": "1997-06-14T15:41:07", "text": "<what was read>", "day": "1997-06-14"}],
    "frames": {"scores": [0.0, 4.2], "skips": [null, 5.0], "seconds": [0.0, 0.033367], "hold": [null, null], "motion": [null, null]}
  }
}
```

- `tape`, `slug`, `stamp_box`, and `settings` are the plan's, as *Plan file* describes
  them; `settings` are the ones `analyze` ran with. `tool_version` is the `analyze`
  that wrote the file.
- `junk` holds one sample every `step` seconds, its `kind` one of `snow`, `blue`,
  `gray`, `black`, and `unstable`, or `null` for picture; `cuts` every candidate the cut detector
  proposed, before any merging; `clock` every stamp reading, its `stamp` the full date
  and time read (ISO, `null` when none parsed), `text` what was read, and `day` the date
  alone (ISO, or `null`).
- `frames` is the cut detector's per-frame scores in decode order, one entry a frame in
  each list: `scores` each frame's change against the frame before (0 for the first
  frame), `skips` the change between the frame before and the frame after (`null` for
  the first and the last frame), and `seconds` each frame's time. The `pairs` detector
  computes them, and they let a later rule find the strongest single-frame or two-frame
  change near a time without decoding the tape again. It is `null` for
  `--cut-detector scenedetect`, whose AdaptiveDetector scores each frame inside the
  library but never the skip scores, so that path has none to hand on. `hold`, one value
  a frame (`null` for the first three, the last two, and any whose window holds a flat
  frame), is how far the picture holds through each frame, which the flash rule
  (*Boundary kinds*) reads. It is optional: a file written before the rule
  has no `hold`, still loads with the same `schema` 1, and is decided with the rule off.
  An older `camsplit` refuses a file that has one, as it refuses any key it does not know.
- `motion`, in `frames` too and one value a frame, is each frame's flow-compensated step
  residual, which the motion rule (*Boundary kinds*) reads.
  It is measured only at the frames the `pairs` rule makes a candidate at the run's own
  cut thresholds, before the minimum scene length spaces them, and is `null` at every
  other frame and wherever the two frames were alike. It is optional just as `hold` is: a
  file written before the rule has no `motion`, still loads with `schema` 1, and is
  decided with the rule off. A `replan` that turns up a candidate `analyze` did not have
  finds no residual there, so it keeps that cut.
- A key the file does not define is refused, as are a number where text belongs, a
  negative time, a `step` of 0, and `frames` `seconds` that are unknown or out of order.
  `decide` reads `frames` to place a `date` boundary on its strongest change, to judge a
  `pairs` cut by the flash and motion rules, and to apply the picture-hold boundary gates.

## cut

`cut` applies one `--plan` to its `--input` tape: one `ffmpeg` re-encode per clip, H.264
video and AAC audio, starting at the clip's `start` and lasting to its `end`. The seek is
on the input side and the clip is re-encoded, so each cut lands on the frame. `start`
and `end` already exclude the trims (`trim_head` and `trim_tail` record what was taken
off); a hand-moved `start` or `end` is cut as written.
A tape named `.mp4`, in any case, is read as MP4 whatever its content says, so a
`.mp4` that is really another container fails the cut; any other tape is read as its
content's format, within the demuxer whitelist (see *Folders*).

Before anything is written, the plan's folder is checked against the tape's input folder
(a plan inside one is refused, since the clips go beside it), the plan is validated, the
tape is fingerprinted, and the plan's tape is matched against `--input` (see *Plan
file*); a plan for another tape stops with exit 2. Then, beside the plan:

- `clips/`, a new folder holding `<slug>_clip01.mp4`, `<slug>_clip02.mp4`, ... in tape
  order. When `clips` is taken (a second cut of an edited plan), the next free name is
  used: `clips-2`, `clips-3`.
- `splits.csv`, or the next free `splits-2.csv`, listing every clip under the header
  `index,file,start,end,duration,flags,first_stamp`. `file` is the clip's path relative
  to the CSV's folder, the clips folder's name then the clip's, so a numbered CSV names
  its own numbered folder; times are seconds to the millisecond; `flags` joins a clip's
  flags with `;`; `first_stamp` is the plan's, or empty. A cell that would open with
  `=`, `+`, `-`, `@`, a tab, or a carriage return is written with a `'` before it, so a
  spreadsheet opening the list shows it as text and never runs it as a formula.

Each clip is encoded under the name `<slug>_clipNN.part.mp4`, which `ffmpeg -n` will not
write over, and probed with `ffprobe`: its duration must be within one frame (at the
tape's rate), plus 0.002 s for the millisecond rounding of the seek and length, of its
planned span, and it must have an audio stream when the tape does. Only then is it
published under its final name, by the same never-overwrite route as every output (see
*Folders*). A clip that fails the check, or whose encode fails, stops the cut with exit
1 and keeps its `.part.mp4` in place for inspection; the clips already published
stay, and no `splits.csv` is written. camsplit never deletes or overwrites an input or
another program's file. The only files it removes are its own temporary files, and
those include a confirmed `.part.mp4` whose final clip name another program took mid-encode:
the cut then fails with a usage error (exit 2) and leaves that program's file as it is.
Move that `clips` folder aside, or cut again into the next free one. The tape is confirmed
unchanged at the end. A successful cut prints the clips folder. The `cut --help` output:

```text
usage: camsplit.py cut [-h] --input INPUT --plan PLAN [--crf CRF]
                       [--preset PRESET] [--audio-bitrate RATE]

Encode each clip a plan.json names from its tape, confirm each lasts its
planned span and has audio, and list them in splits.csv. The tape is only
read; a plan made for another tape is refused, and nothing is overwritten.

options:
  -h, --help            show this help message and exit
  --input INPUT         the tape the plan was made for
  --plan PLAN           the plan.json to cut by; the clips are written beside
                        it

encoding:
  --crf CRF             x264 quality, 0 to 51: lower is better and larger
                        (default: 18)
  --preset PRESET       x264 speed preset, ultrafast to placebo: slower packs
                        smaller (default: medium)
  --audio-bitrate RATE  the AAC audio bitrate, in kilobits per second
                        (default: 192k)

Prerequisites: ffmpeg, built with libx264 and the aac encoder, and ffprobe on
PATH; cut exits 2 naming a missing one. The clips go to a new clips folder
beside the plan (clips-2 when clips is taken), listed in a new splits.csv
beside it.
```

## split

`split` takes every `analyze` option (including `--input-dir` and `--recursive`) and every
`cut` encoding option (`--crf`, `--preset`, `--audio-bitrate`), and for each tape runs
`analyze` into a new run folder, `cut` by the `plan.json` just written there, and `clean`
(video and audio, with the `clean` defaults and `split`'s `--crf`/`--preset`) unless
`--no-clean` skips cleaning, so the run folder ends up holding the signals, the plan, the
report, `clips/`, `splits.csv`, and `clean/`. Every program
and every work folder is checked before any tape is read, as for `analyze`. A tape that fails any
step prints `FAIL <tape>: <reason>` and the next tape still runs; a tape that passes
prints `OK <tape> -> <clean folder> (<n> clips)` (or `<clips folder>` with `--no-clean`).
The exit code is 0 when every tape passed and 1 when any failed.

`--progress-lines` (off by default) prints one line per step as it starts, for a
progress bar: `tape: step <n> of 8` for audio, features, cuts, stamp, clock, plan,
report, and cut, each flushed at once and counted afresh for each tape, before that
tape's `OK` or `FAIL` line. A tape with no stamp still counts all eight; a tape that
fails partway prints fewer step lines, only those of the steps it started, before its
`FAIL` line. Without it,
`split` prints only the lines above.

The `split --help` output:

```text
usage: camsplit.py split [-h] [--input INPUT] [--input-dir DIR] [--recursive]
                         [--resume] [--keep-clock-scratch] [--work WORK]
                         [--cut-detector {pairs,scenedetect}]
                         [--cut-threshold RATIO] [--cut-pair-threshold RATIO]
                         [--min-gap SECONDS] [--jump-forward SECONDS]
                         [--jump-backward SECONDS] [--clock-window SECONDS]
                         [--stable-tolerance SECONDS] [--edge-cap SECONDS]
                         [--short-clip SECONDS] [--min-clip SECONDS]
                         [--junk-edge SECONDS] [--min-stable-span SECONDS]
                         [--cut-merge SECONDS] [--day-vote SECONDS]
                         [--fade-gap SECONDS] [--date-snap-floor SHARE]
                         [--revert-window SECONDS]
                         [--snow-stamp-readings COUNT]
                         [--glitch-support SECONDS]
                         [--flash-skip-share-max SHARE]
                         [--flash-hold-min VALUE]
                         [--motion-residual-max VALUE]
                         [--misread-digits COUNT] [--gap-hold-max VALUE]
                         [--gap-score-max VALUE] [--cut-hold-max VALUE]
                         [--cut-audio-step-min VALUE] [--min-year YEAR]
                         [--max-year YEAR] [--date-hold-max VALUE]
                         [--black-y-max VALUE] [--flat-std-max VALUE]
                         [--blue-u-min VALUE] [--gray-chroma-max VALUE]
                         [--snow-noise-strong VALUE] [--snow-noise-weak VALUE]
                         [--hiss-flatness-min VALUE] [--hiss-rms-db-min VALUE]
                         [--unstable-motion-min VALUE] [--crf CRF]
                         [--preset PRESET] [--audio-bitrate RATE] [--no-clean]
                         [--progress-lines]

Run analyze, cut by the plan it writes, and clean the clips (video and audio,
unless --no-clean) on each tape. Tapes are only read; a tape that fails is
reported and the rest still run.

options:
  -h, --help            show this help message and exit
  --input INPUT         a tape to analyze; repeat for more (default: [])
  --input-dir DIR       a folder of tapes to analyze; repeat for more
                        (default: [])
  --recursive           descend into subfolders of each --input-dir (default:
                        False)
  --resume              skip any tape that already has a completed run in the
                        work folder (default: False)
  --keep-clock-scratch  keep raw per-frame stamp crops in .scratch/clock
                        instead of using a local temp folder (saves gigabytes
                        on ExFAT drives when off) (default: False)
  --work WORK           the work folder; omitted, the work folder for the
                        tape's area or --input-dir (default: None)
  --cut-detector {pairs,scenedetect}
                        the hard-cut detector (default: pairs)
  --cut-threshold RATIO
                        the cut detector's sensitivity: lower finds more cuts,
                        and more false ones (default: 3.0)
  --cut-pair-threshold RATIO
                        the pairs detector's sensitivity to a change split
                        over two frames (default: 6.0)
  --no-clean            skip cleaning the cut clips after cut (default: False)
  --progress-lines      prints one line per step as it starts, for a progress
                        bar (default: False)

decision thresholds:
  --min-gap SECONDS     the shortest junk run between recordings that is a gap
                        (default: 0.3)
  --jump-forward SECONDS
                        a forward clock jump past this marks a new recording
                        (default: 2.0)
  --jump-backward SECONDS
                        a backward clock jump past this marks a new recording
                        (default: 1.0)
  --clock-window SECONDS
                        how far either side of a cut its clock jump is looked
                        for (default: 3.0)
  --stable-tolerance SECONDS
                        how far two readings may drift and still tick on
                        together (default: 1.5)
  --edge-cap SECONDS    the most unstable picture trimmed off a clip's end
                        (default: 1.5)
  --short-clip SECONDS  a clip shorter than this is flagged short (default:
                        2.0)
  --min-clip SECONDS    a clip shorter than this is dropped and listed in the
                        report; 0 drops none (default: 1.0)
  --junk-edge SECONDS   a cut this close to a junk run is that run's own edge
                        (default: 1.0)
  --min-stable-span SECONDS
                        a stable clock run shorter than this may be a misread
                        (default: 1.0)
  --cut-merge SECONDS   cut candidates at most this far apart are one cut
                        (default: 1.0)
  --day-vote SECONDS    the dates read this far either side of a reading vote
                        on its date (default: 20.0)
  --fade-gap SECONDS    a black gap shorter than this that the clock ticks on
                        through is a fade, not a gap; 0 turns it off (default:
                        3.0)
  --date-snap-floor SHARE
                        a share of the cut thresholds: a date boundary moves
                        to the strongest change between its readings that
                        reaches it; 0 keeps it midway (default: 0.7)
  --revert-window SECONDS
                        a date or clock stamp that changes back within this,
                        with no cut or gap (nor, for a date, kept clock
                        change) between, is a misread and both its boundaries
                        are rejected; 0 turns it off (default: 60.0)
  --snow-stamp-readings COUNT
                        a snow gap with at least this many dates read in it is
                        picture, not a gap, unless the stamp changes across
                        it; 0 turns it off (default: 1)
  --glitch-support SECONDS
                        a cut made only of junk runs under --min-gap is kept
                        only with a detector's cut this near one of them; 0
                        keeps every one (default: 1.0)
  --flash-skip-share-max SHARE
                        a pairs cut only the single-frame rule gives, whose
                        pair's skip score is under this share of its larger
                        half, is a flash when the picture holds
                        (--flash-hold-min); 0 turns the rule off (default:
                        0.885)
  --flash-hold-min VALUE
                        a correlation: such a cut is a flash, and dropped,
                        when the frame 3 before it correlates over this with
                        each of the 5 frames after that (default: 0.734)
  --motion-residual-max VALUE
                        a pairs cut whose flow-compensated step residual is at
                        or below this is motion, not a camera stop, and is
                        dropped; 0 or less turns the rule off (default: 0.8)
  --misread-digits COUNT
                        a clock jump no cut claims whose reading after differs
                        from the one before, carried on by the tape time
                        within 1 s, in at least 1 and at most this many date,
                        hour, and minute digits, at a minute rollover or a
                        whole number of days off, is a misread and is
                        rejected; 0 or less turns it off (default: 1)
  --gap-hold-max VALUE  a gap whose peak-score frame's picture hold is over
                        this and peak score is under --gap-score-max is
                        picture, not a gap, and is rejected; 0 or less, or 1
                        or more, turns the rule off (default: 0.4)
  --gap-score-max VALUE
                        the peak content score a gap must stay under for
                        --gap-hold-max to reject it; 0 or less turns the rule
                        off (default: 26.0)
  --cut-hold-max VALUE  an unconfirmed cut whose peak-score frame's picture
                        hold is over this is rejected when a high-score frame
                        lies within 5 s or its audio spectral step is under
                        --cut-audio-step-min; 0 or less, or 1 or more, turns
                        the rule off (default: 0.7)
  --cut-audio-step-min VALUE
                        the audio spectral step (cosine distance) an
                        unconfirmed cut with picture hold over --cut-hold-max
                        must reach to survive on audio alone; 0 or less turns
                        the audio check off (default: 0.06)
  --min-year YEAR       earliest plausible stamp year; 0 or less turns the
                        lower bound off (default: 1975)
  --max-year YEAR       latest plausible stamp year; 0 uses the current year,
                        negative turns the upper bound off (default: 0)
  --date-hold-max VALUE
                        a date-only boundary whose picture hold at the
                        boundary is over this is rejected as an OCR flicker; 0
                        or less, or 1 or more, turns the rule off (default:
                        0.6)

junk thresholds:
  --black-y-max VALUE   the highest mean luma a black field has (default:
                        36.0)
  --flat-std-max VALUE  the most luma spread a flat (generated) field has
                        (default: 10.0)
  --blue-u-min VALUE    the least mean U chroma a blue field has (default:
                        160.0)
  --gray-chroma-max VALUE
                        how far U and V chroma may sit from neutral 128 for a
                        flat field to count as gray; 0 or less turns the rule
                        off (default: 12.0)
  --snow-noise-strong VALUE
                        noise at or past this is snow whatever the audio
                        (default: 30.0)
  --snow-noise-weak VALUE
                        noise at or past this is snow when the audio is hiss
                        (default: 22.0)
  --hiss-flatness-min VALUE
                        the least spectral flatness of tape hiss (default:
                        0.35)
  --hiss-rms-db-min VALUE
                        the least loudness of tape hiss, in dB (default:
                        -40.0)
  --unstable-motion-min VALUE
                        frame-to-frame change at or past this is unstable
                        picture (default: 60.0)

encoding:
  --crf CRF             x264 quality, 0 to 51: lower is better and larger
                        (default: 18)
  --preset PRESET       x264 speed preset, ultrafast to placebo: slower packs
                        smaller (default: medium)
  --audio-bitrate RATE  the AAC audio bitrate, in kilobits per second
                        (default: 192k)

Prerequisites: ffmpeg (with libx264 and aac), ffprobe, and tesseract on PATH;
split exits 2 naming a missing one before any tape is read. Each tape's
results go to a new WORK/<slug>/run-NN folder: analyze's signals.json,
plan.json, and report.html, then cut's clips folder and splits.csv, and
clean's clean folder (unless --no-clean).
```

## evaluate

`evaluate` measures a plan against a split you made by hand, a reviewed boundary
list, or both: give `--hand-dir`, `--truth`, or both; giving neither is a usage error
(exit 2). The hand split is a `--hand-dir` folder of clips cut from the `--input` tape, one
per stretch you kept; the list is described under *A reviewed boundary list*
below. Make the clips with any video editor or with `ffmpeg`, cutting each recording
you want kept out of the tape, and name them so their natural name order is tape order
(`01.mp4`, `02.mp4`, ...). Keep them in a folder of their own, one per tape, inside the
area's `inputs` folder (`inputs/hand/` in the layout under *Work area*), since
camsplit only reads them. The hand clips are
the video files in that folder (`.mp4`, `.m4v`, `.mov`, `.mkv`, `.avi`, `.mpg`, `.mpeg`,
`.mts`, `.ts`, `.dv`, any case), hidden files skipped, taken in natural name order, so
`2.mp4` comes before `10.mp4`. The plan must be for this tape (see *Plan file*).

Each hand clip is found in the tape by its picture. The tape and each clip are decoded
to gray 32 x 24 frames at 10 frames per second, area-scaled so the re-encoding's noise
averages out, and the clip's first 3 seconds (all of it when shorter) are matched
against the tape. A coarse pass scores every tape frame the window could start at by
the window's first, middle, and last frames, and keeps the 50 best that lie at least 3
frames apart, so a long static opening, where every frame ties on the first frame
alone, still hands distinct places on. Each of those is scored over the whole window,
and the lowest mean absolute difference wins. A clip is placed at that frame and lasts
its own probed duration; because the tape is sampled 10 times a second, a placement can
be up to 0.1 s late. Its `error` is that difference per pixel, 0 to 255: on synthetic
tapes, 0.8 to 3.7 for a clip cut from the tape, 27 for one from a tape whose picture
differs. An error above 10 prints `warning: <clip> matches weakly (error <e>)` and sets
the clip's `weak` flag in the result; the clip is still scored.

The hand clips must follow one another in the tape in name order. A clip placed before
the one named ahead of it, or overlapping it by more than 0.2 s (one sample on each
clip's edge), stops the run with exit 2, naming both files: the names or the clips are
not what they seem, and scoring them anyway would grade the plan against a wrong
answer. The junctions between consecutive clips are the **reference cuts**, each the
span from one clip's end to the next one's start (a single point where they touch). A
plan boundary may match a reference cut when it overlaps that span widened by
`--tolerance` seconds on each side. Matching is one-to-one, nearest pair first: each
reference cut takes at most one boundary and each boundary at most one cut. The
**recall** is the share of reference cuts matched, 1.0 when there are none; a boundary
left unmatched, even one near a cut another boundary took, is an **extra**. A hand split often
keeps two recordings in one clip, so an extra is not necessarily wrong: it is a
boundary to look at in the report.

### A reviewed boundary list

A hand split cannot tell a real recording change you kept inside one clip from a
false split, so it counts both as extras. A **reviewed boundary list** (`--truth FILE`)
records, for one tape, each candidate boundary someone judged on the footage. By
convention it is named `<tape stem>.boundaries.json` and kept in a folder beside the
footage, never inside the read-only inputs. It is not the `<tape>.truth.json` that
`synth` writes, which is the synthetic tape's ground truth:

```json
{
  "schema": 1,
  "kind": "camsplit-reviewed-boundaries",
  "tape": {"name": "<file name>", "size": 123, "sha256": "<64 hex>"},
  "entries": [
    {"start": 12.6, "end": 12.7, "verdict": "real", "judged_by": "assisted", "evidence": "<short text>"}
  ]
}
```

`kind` and `schema` must be exactly these. `tape` names the tape the list was judged on:
its size in bytes and SHA-256 must equal the `--input` tape's, or the run exits 2 before
anything is decoded (the name is not compared, so a renamed tape still matches). Each
entry is a span in tape seconds, `start` at most `end`, both finite and at least 0 (a
point has both equal), and the entries are sorted by `start`. `verdict` is `real`,
`not_real`, `likely`, or `unsure`; `judged_by` is `self` or `assisted`; `evidence` is
free text and may be empty. `self` means you judged the entry yourself on the footage;
`assisted` means someone or something else judged it for you (a helper, or a review pass
over the report), so it is not yet your verdict. camsplit scores both alike: the field
records whose verdict an entry carries, so a later review knows which ones you have yet
to confirm. The earlier words `owner` and `session` are still read, as `self` and
`assisted`. A key not named here, on an entry or on the list, is
ignored, so a reviewer may keep a note beside an entry. Anything else malformed exits 2,
naming the file and the problem: a key given twice in one object, say, or `NaN` or
`Infinity` anywhere, which plan.json and signals.json refuse alike.

To fill in the `tape` block for a list of your own, print the tape's size in bytes and
its SHA-256 with the interpreter camsplit runs under (here for a tape in `~/tapes`):

```bash
python -c 'import hashlib, os, sys; p = sys.argv[1]; print(os.path.getsize(p)); print(hashlib.file_digest(open(p, "rb"), "sha256").hexdigest())' ~/tapes/inputs/tape.mp4
```

Plan boundaries pair with entries by the rule the reference cuts use: one-to-one,
nearest pair first, an entry's span widened by `--tolerance` on each side, whatever the
verdict. Then:

- the list's **recall** is the share of `real` entries matched, 1.0 when there are none;
- a boundary paired with a `not_real` entry is **false**;
- one paired with a `likely` or `unsure` entry is **doubtful**: it counts neither for
  nor against the plan;
- one paired with no entry is **unjudged**: the list never judged it.

### What a run checks, prints, and writes

Before anything is read, the plan's folder is checked against the tape's folder, the
hand clips' folder, and the list's folder (a plan inside any of them is refused, since
the result goes beside it). Every input (the tape, each hand clip, and the list) is
fingerprinted first and confirmed unchanged at the end, and the hand folder must still
hold the same clips; a change exits 1. With hand clips, the run prints one line per
located clip, the recall, each missed reference cut with its tape time, and the extra
count with how many of those lie inside the **hand-split span**, from the first hand
clip's start to the last one's end (`extra boundaries: <n> (<m> inside the hand-split
span)`). Outside that span you split nothing, so an extra there is footage never
judged; inside it, an extra is a false split or a camera stop you kept within one
clip. With a list, it then prints the list's block:

```text
truth list <file>: recall <r> (<m> of <n> real entries matched)
missed real entry at <start>-<end> s
false boundaries: <f>, doubtful: <d>, unjudged: <u>
```

one `missed` line per real entry no boundary matched. It then writes `evaluate.json`
beside the plan (the next free `evaluate-2.json` when it is taken), never over an
existing file. Schema 2 holds the hand clips' fields under `hand` and the list's under
`truth`, each `null` when its option was not given; the top-level `recall` and `passed`
are the gating recall's, the list's when `--truth` is given and the hand cuts' when it
is not:

```json
{
  "schema": 2,
  "tool_version": "0.1.0",
  "tape": "<file name>",
  "plan": "plan.json",
  "tolerance": 1.0,
  "min_recall": 1.0,
  "recall": 1.0,
  "passed": true,
  "hand": {
    "recall": 1.0,
    "extra": 1,
    "extra_inside": 1,
    "located": [{"name": "<hand clip>", "start": 1.6, "end": 12.6, "error": 1.1, "weak": false}],
    "reference_cuts": [{"start": 12.6, "end": 14.6, "matched": true}]
  },
  "truth": {
    "file": "<tape stem>.boundaries.json",
    "recall": 1.0,
    "real": 1,
    "matched": 1,
    "false": 0,
    "doubtful": 0,
    "unjudged": 1,
    "entries": [{"start": 12.6, "end": 14.6, "verdict": "real", "matched": true}]
  }
}
```

An entry's `matched` says a boundary paired with it, whatever its verdict. Schema 1 had
the hand fields at the top level and no list.

It exits 0 when the gating recall is at least `--min-recall` and 1 when it is below. The
`evaluate --help` output:

```text
usage: camsplit.py evaluate [-h] --input INPUT [--hand-dir DIR] [--truth FILE]
                            --plan PLAN [--tolerance SECONDS]
                            [--min-recall SHARE]

Score the plan's boundaries against your hand-made clips of the tape (each
located by its picture; the junctions between them are the reference cuts), a
reviewed boundary list for the tape, or both. Every input is only read.

options:
  -h, --help           show this help message and exit
  --input INPUT        the tape the plan was made for
  --hand-dir DIR       the folder of hand-made clips of the tape, taken in
                       natural name order (default: None)
  --truth FILE         a reviewed boundary list for the tape (<tape
                       stem>.boundaries.json) (default: None)
  --plan PLAN          the plan.json to score; the result is written beside it
  --tolerance SECONDS  seconds a boundary may lie outside a hand cut or a list
                       entry and still match it (default: 1.0)
  --min-recall SHARE   exit 1 when the recall (the list's with --truth) is
                       below this (default: 1.0)

Give --hand-dir, --truth, or both. Prerequisites: ffmpeg and ffprobe on PATH;
evaluate exits 2 naming a missing one. The result goes to a new evaluate.json
beside the plan (evaluate-2.json when evaluate.json is taken). Exits 1 when
the recall is below --min-recall: the list's with --truth, else the hand
cuts'.
```

## categorize

`categorize` sorts the clips `cut` made into folders by the date their stamp shows, and
describes each one. Run it on a clips folder (`--clips-dir`, repeated for each tape): it
votes one camera date per clip from the stamp readings inside the clip's span of the
tape, copies the clip into a new `WORK/categorized/run-NN` folder, and writes a text
record beside the copy. It reads no network, and talks only to an Ollama server it starts
on this machine's loopback address with hosted models turned off; it only reads the clips
folders and every file beside their plans.

Each clip's span comes from a splits row, never from its number or its name. The plan
is `--plan`, else `plan.json` in the clips folder's parent, and `signals.json` sits
beside it. The splits file is `--splits`, else the one beside the plan whose rows all
name this clips folder, else (for a folder none names, such as a cleaned copy) each clip is
matched by its file name across every splits file there. A clip no splits row names is
never guessed: it fails alone, as `FAIL <clip>: <reason>`, and the run goes on. `--plan`
and `--splits` are only for one `--clips-dir`. The work folder is `--work`, else the
clips folder's nearest ancestor named `work`; with neither, the run exits 2.

The clips are the `.mp4` files in the folder, taken in natural name order. Each is read
as MP4 (`-f mp4`) by every frame grab and the audio extraction, whatever the file holds:
a `.mp4` that is really an `ffconcat` script fails that read rather than pulling in a
file `categorize` never listed, and the demuxer whitelist every read carries (see
*Folders*) stands behind it. Every check
runs before any write: the folders and the files beside the plan, the settings, the
programs and models, that no two folders hold clips of one tape, and that the run folder
is not inside an input. Then each clip is done in tape order, and the next clip still
runs when one fails. Each clip's line is printed as soon as it is done: `OK <clip> ->
<copy> (<flags>)`, with the flags left out when none were raised, or `FAIL <clip>:
<reason>`, then `<n> clips: <p> passed, <f> failed -> <run folder>`. A failed copy,
link, folder, or text record's reason names files only, here and in `categorize.json`:
every path under the clips folder, the run folder, the temporary folder, or the home
folder is cut to the part below it.

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--clips-dir DIR` | required | A folder of clips cut from one tape; repeat it for each tape. |
| `--plan FILE` | `plan.json` in the clips folder's parent | The plan the clips were cut from. |
| `--splits FILE` | found beside the plan | The splits file naming each clip's span. |
| `--use-latest-signals` | off | Read `signals.json` from the highest-numbered sibling `run-NN` folder beside the plan's run folder instead of the plan's own `signals.json`. |
| `--date-overrides FILE` | none | JSON file mapping clip file names to verified dates (`{"day": "YYYY-MM-DD", "time": "HH:MM"}`, `time` optional) or `{"undated": true}`, overriding the stamp vote. |
| `--work DIR` | the nearest ancestor named `work` | The folder `categorized` is made in. |
| `--min-confidence SHARE` | 0.8 | The share of a clip's stamp readings its date needs to be trusted, above 0 and at most 1. |
| `--reset-years YEARS` | none | Comma-separated 4-digit years to flag as `reset-clock` (for example `1986` or `1986,1990`), in addition to any year seen with January 1 on a tape. |
| `--link` | off | Hard-link each clip instead of copying it. One volume only, and never edit a linked clip in place, since that edits the original. |
| `--resume` | off | Carry over clips that already passed in an earlier matching run (`categorize.json` or `progress.jsonl`) instead of re-running OCR, scene captions, and transcription. |
| `--clean-names` | off | Name output clips cleanly from date, short scene or title summary, and compact tape tag (`YYYY-MM-DD - <summary> (<tag> cNN).mp4` for dated clips, `<tag> cNN - <summary>.mp4` for undated). When scene captions and title text are unavailable (for example without Ollama or with `--no-scene`), falls back to the clean date and compact tag without a summary. |
| `--separate-notes` | off | Write each clip's `.txt` sidecar into a mirrored `notes/` folder (`notes/by_year/...` and `notes/undated/...`) instead of beside the video file. `--resume` reads prior sidecars from either location. |
| `--transcript`, `--no-transcript` | `auto` | Without either, the transcript is made when `whisper-cli` and both model files are installed, and otherwise each text record says `not made (<what is missing and where it goes>)` and the run goes on. `--transcript` requires it: a missing program or model exits 2 before any clip is read. `--no-transcript` makes none, so `whisper-cli` and its models are not needed. Given together, they are a usage error. |
| `--whisper-model FILE` | `ggml-large-v3-turbo.bin` in the models folder | The Whisper model file. |
| `--vad-model FILE` | `ggml-silero-v6.2.0.bin` in the models folder | The voice activity model. |
| `--language CODE` | `en` | The spoken language Whisper is told, as two or three lowercase letters; `auto` detects it. |
| `--scene`, `--no-scene` | `auto` | Without either, each clip gets a one-sentence scene caption when Ollama, its models folder, and the caption model are installed, and otherwise its text record says `not made (<what is missing and where it goes>)` and the run goes on. `--scene` requires it: anything missing exits 2 before any clip is read. `--no-scene` makes none, so Ollama is not needed. Given together, they are a usage error. |
| `--caption-model NAME` | `qwen2.5vl:3b` | The local Ollama vision model that captions each clip. A model Ollama runs on its hosted service (a name ending `-cloud` or holding `:cloud`) is refused with exit 2. |
| `--ollama-models DIR` | `ollama` in the models folder | The folder of Ollama models camsplit's own server reads. |
| `--progress-lines` | off | Prints one line per step as it starts, for a progress bar: `clips: clip <n> of <N>` before each clip's `OK` or `FAIL` line, flushed at once, `<n>` counted across every tape and `<N>` every clip, those no splits row names included. |

### The run folder

```text
<work>/categorized/run-01/
  by_year/1997/1997-06-14_1541_tape_clip07.mp4   a clip whose date is trusted
  by_year/1997/1997-06-14_1541_tape_clip07.txt   its text record
  undated/no_date/tape_clip08.mp4                a clip with no date stamp (no-stamp)
  undated/no_date/tape_clip08.txt
  undated/untrusted_date/tape_clip09.mp4         a clip with any other flag raised
  undated/untrusted_date/tape_clip09.txt
  categorize.json                                the run's record
```

A dated copy is named for its day, the time read from the stamp when there is one
(`HHMM`, no colon), and the clip's own `<tape>_clipNN.mp4` name, so it traces back to its
clip. An undated copy keeps that name alone. Nothing is overwritten: every run is a new
`run-NN`, and a name already in use fails only its clip. A clip that is a symbolic link is
copied from its target, and under `--link` the hard link is to the target.

### Flags

A clip is dated only when no flag is raised. Any flag sends it to `undated/`, and the
flag is reported, never fixed: the voted date is still printed in the clip's text record.
A clip with no dated readings in its span is flagged `no-stamp` and nothing else.

| Flag | Raised when |
| --- | --- |
| `no-stamp` | No stamp reading inside the clip's span gave a date (routes to `undated/no_date/`). |
| `low-confidence` | The winning date's share of the readings is under `--min-confidence`, or fewer than 3 readings gave a date (a unanimous 2-of-2 vote passes on clips shorter than 3 s). |
| `implausible` | The voted year is before 1980 or after this year. |
| `reset-clock` | The voted date is January 1, falls in a year seen with January 1 on the same tape (reset-year drift), or falls in `--reset-years`. |
| `out-of-order` | The voted date is earlier than the nearest dated clips on both sides of it on the same tape. |

### The text record

Each copy has a `.txt` beside it, six labeled lines and nothing else. Text a machine read
(title lines, speech, an error) is folded onto one line, and each label's value begins at
the same column:

```text
Clip:        tape_clip07.mp4  (from tape.mp4 at 00:41:12.300 to 00:47:02.100)
Camera date: 1997-06-14 15:41 (camera clock, 41 of 44 readings agree, 0.93; may be wrong)
Flags:       none
Title text:  [machine-read] <recurring overlay lines, or none read>
Scene:       [machine-generated, local Ollama qwen2.5vl:3b] A child blows out candles on a cake.
Transcript:  [machine-generated, local Whisper] <speech>
```

An undated clip's `Camera date:` line says why, as the word `undated`, a colon, and the first flag's
reason (`no stamp read`, `0.62 of 13 readings`, `implausible year 1962`, `reset clock:
January 1, 1998`, `earlier than the clips on both sides`), then the day the clock showed
in parentheses when one was voted. The title lines are read from a few frames of
the clip, with the date stamp's box blacked out, and kept only when they recur across
frames; the line reads `none read` when none did, or `not read (<why>)` when the read
failed. The transcript line reads `(no speech detected)` when Whisper heard none, `not
made (--no-transcript)` when `--no-transcript` is given, `not made (<what is missing and
where it goes>)` when `whisper-cli` or a model is not installed and `--transcript` was not
given, and `not made (<why>)` when it failed.

The scene line is one sentence from the local vision model, prefixed `[machine-generated,
local Ollama <model>]`. It names people only as a person, people, a child, or an adult,
and never says who anyone is, what text is on screen, or what date it is, so it cannot
carry a second date to disagree with the stamp's. It reads `not made (--no-scene)` when
`--no-scene` is given, `not made (<what is missing and where it goes>)` when Ollama, its
models folder, or the model is missing and `--scene` was not given, and `not made
(<why>)` when the frames or the request failed or the model gave an empty answer, which
fails the clip. The model's answer is folded onto one line, its control characters
removed, and cut to 300 characters.

Each `<why>` names the program and the files, never a folder of the machine: a program's
path is cut to its name, and every path under the clips folder, the scratch folder, the
models' folders, the temporary folder, or the home folder is cut to the part below it, so
a record can be shared. A failed title read, scene caption, or transcript fails the clip
(a transcript or caption left out because it is not installed does not), but its copy and
its text record are kept. The camera date is the camera clock's, and it may be wrong.

### categorize.json

Beside the copies, `categorize.json` records the run: the `schema` and `tool_version`,
the `settings` (including `this_year`, the latest year taken as plausible, `clean_names`,
`separate_notes`, and `reset_years`), with `transcript` as `auto`, `require`, or `off`,
`scene` as `auto`, `require`, or `off`, `caption_model`, and `ollama_models`, under
schema `2`, each input (the clips folder, plan, signals, and splits paths, and every file
read with its size, modification time, SHA-256, and whether it `changed`), one row per
clip (its source, tape, index, span, destination, `vote` including `override` when
verified via `--date-overrides` or `recategorize`, flags, title status, each clip's
`scene` status and detail beside its `transcript` (the caption itself is in the text
record), `ok`, and `reason`), and the `passed` and `failed` counts. Each input is
fingerprinted before the run and confirmed after it. An input that changed is recorded,
and the run exits 1.

### Exit codes

0 when every clip passed. 1 when any clip failed (a clip no splits row names, a failed
copy or read, a name already in use), an input changed during the run, or camsplit's own
Ollama server could not be stopped (once the record was written, or, when the caption
model was missing and the run would have gone on without captions, before any clip was
read). 2 for a usage error, a missing program, a missing `whisper-cli` or model under
`--transcript`, a missing Ollama, models folder, or caption model under `--scene`, a
hosted caption model, or an unreadable input; all of these are found before anything is
written. The unreadable inputs include a splits file that cannot be read or holds a bad
row, a span that ends more than a week into the tape, and no splits file beside the plan
when `--splits` is not given. The usage errors are:

- a `--min-confidence` that is not above 0 and at most 1;
- a `--language` that is not `auto` or two or three lowercase letters;
- `--plan` or `--splits` given with several clips folders;
- two clips folders holding clips of one tape;
- two splits files beside the plan that both name one clips folder (`--splits` chooses);
- a clip with two different spans across the splits files (`--splits` names the one);
- no work folder to use, when the clips folder is under none named `work` and `--work`
  is not given;
- a run folder inside an input folder;
- `--link` with the clips and the run folder on different volumes;
- `--transcript` and `--no-transcript` given together;
- `--scene` and `--no-scene` given together.

`categorize --help` prints every option with its live default, including the models
folder for this machine, and the prerequisites above. The options are registered in
`src/cs_categorize_cli.py`, and `tests/test_cs_categorize_doc.py` holds the table above
to that parser: the same options, and each literal default in the table equal to the
parser's.

## compare

`compare` is the instrument for choosing which cleanup filters, and how strong, suit a
tape: it renders a short excerpt of one `--input` clip beside itself after each
candidate filter, as a side-by-side video and as stills, and times each filter. It
cleans nothing; the clip is only read, fingerprinted first and confirmed unchanged
last. Run it on a clip under an area's `inputs` folder, or pass `--work`. A clip named
`.mp4`, in any case, is read as MP4 (`-f mp4`) by its probe and every pass, whatever
the file holds, so one that is really an `ffconcat` script fails rather than pulling in
a file never named; a clip or tape in any other container is read by its content, but
only as one of the containers camsplit accepts (the demuxer whitelist, see *Folders*),
so an `ffconcat` script of any name fails the same way. With
`--audio` it compares the clip's sound instead, with a pair of audio players per filter,
so the audio filters can be chosen by ear (see *Comparing the sound*); everything up to
that heading describes a picture run.

The excerpt is `--seconds` long (at most 120) from `--start`, cut short at the clip's
end; a `--start` at or past the end, an excerpt holding no whole frame, or one whose
video decodes to no frame at all (a clip whose audio runs on past its video's end) is
refused with exit 2. A run then:

1. measures the excerpt's interlacing once, with `ffmpeg`'s `idet` filter, reading its
   `Multi frame detection: TFF: N BFF: N Progressive: N Undetermined: N` summary. The
   verdict is `undetermined` when idet left more frames uncalled than it called (grain
   does this), else `interlaced` when the TFF and BFF frames together outnumber the
   progressive ones, else `progressive`; with no summary to read it is `unknown`. idet
   calls every frame once, so its four counts add up to the frames the excerpt decodes
   to, and that is the excerpt's frame count from here on. The clip's probed duration
   is its container's, which longer audio can stretch past the last video frame, so the
   estimate from it, `floor(seconds * fps)`, is used only when no summary was read.
   With a `--baseline` (see *The baseline*), a second pass then measures the picture
   after it, and every step below works on that picture.
2. takes the unfiltered stills, as PNG, at the still picks: `--stills` frame indexes
   spread evenly over the excerpt's frames, frame `round((i + 0.5) / K * frames)` for
   each `i` from 0 to `K - 1`, clamped to the last frame and made unique, so a very
   short excerpt gives fewer.
3. for each variant, in order: a **timing pass**, the baseline (if any) then the
   filter over the excerpt
   into `ffmpeg`'s null output, whose wall time gives the variant's speed as the
   excerpt's length over it (`2.00x real time` is twice as fast as playback; this is
   the filter's speed with no encode in it), then one **render** decoding the excerpt
   once into the side-by-side video (the original left, the filtered picture right,
   both `yuv420p`, joined by `hstack`; H.264 at CRF 16, preset `medium`, no audio) and
   the filtered stills, each taken from the filter's own output before any encode, so a
   still shows the filter and not H.264. Every output must then be there and not empty
   (`ffmpeg` exits 0 having written no PNG for a pick it never reached), and `ffprobe`
   counts the video's frames: it must be twice the clip's width, the clip's height, and
   hold as many frames as the excerpt, so the two sides stay in step.

A variant whose `ffmpeg` fails (a misspelled filter, or one that changes the picture's
height so `hstack` refuses it), that leaves an output unwritten, or whose video is the
wrong size (a filter that changed the width) or holds the wrong number of frames (one
that changed the frame rate, such as `fps=10`) is recorded `FAIL` with a one-line
reason; its part files are removed, and the next variant runs. When `hstack` refused a
render, one frame of the baseline (if any) then the filter is run to read the filtered picture's size, so
the reason names the size rather than `ffmpeg`'s closing errors. A failure of the `idet`
pass, the baseline's measuring pass, or the unfiltered stills, or a missing unfiltered still, stops the run (exit 1);
so does a changed clip, which is checked on that way out too.

Each output's part file is created empty and exclusively before `ffmpeg` runs, and
`ffmpeg` writes into it with `-y`, so the only files a failure removes are ones this run
made: a part name another program already holds fails the variant and is left as it
is.

### The variants

`--variants` takes the same inline JSON as `synth --recipe`, a list of 1 to 32
objects, each holding exactly a `name` and a `filter`:

```json
[{"name": "soft", "filter": "hqdn3d=4:3:6:4.5"}, {"name": "band", "filter": "drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill"}]
```

A `name` names the variant's files, so it is 1 to 40 lowercase letters, digits, `_`
or `-`, starting with a letter or digit, used once, and never `original`, which the
unfiltered stills carry. A `filter` is 1 to 1000 characters of one linear `ffmpeg`
filter chain, spliced into the render's graph, so it holds no `;`, `[`, `]`, or line
break, no other control character (a tab, a NUL, DEL) or lone surrogate, which no argv
can carry, and no empty filter between its commas. It must end where it seems to: no
unclosed quote or trailing backslash, which would carry `ffmpeg`'s parse on into
whatever the graph puts after it. Each of its filters must be one of an
allowlist: the built-in list's (`bwdif`, `drawbox`, `chromashift`, `hqdn3d`,
`atadenoise`, `fftdnoiz`, `bm3d`, `nlmeans`, `deshake`, `normalize`) and `null`,
`format`, `yadif`, `rgbashift`, `eq`, `colorlevels`, `colorbalance`, `hue`, `unsharp`,
`crop`, `pad`, `scale`, and `fps`. It is an allowlist because many `ffmpeg` filters open
a file by name, and some write one: `metadata`'s print mode writes to its `file`, which
can be the clip itself, as can `signature`'s `filename`, while `drawtext`, `movie` and
`sendcmd` read one. Each allowed filter was checked to take no path, but for `deshake`,
whose `filename` writes a motion log: it takes only named options here, never
`filename`, since a positional value can reach it by its place. No option, in any
filter, may begin with `/`, the form in which `ffmpeg` 7 and later read an option's
value from a file. Names and options are read as `ffmpeg` reads them, quotes and
backslash escapes undone and an `@` instance suffix dropped, so neither hides one.
Anything else exits 2 naming the variant and the filter. Omitted, the built-in list, in
this order:

| Name | Filter |
| --- | --- |
| `bwdif` | `bwdif=mode=send_frame:parity=auto:deint=all` |
| `band_8` | `drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill` |
| `band_12` | `drawbox=x=0:y=ih-ih/40:w=iw:h=ih/40:color=black:t=fill` |
| `chroma_left_2` | `chromashift=cbh=-2:crh=-2` |
| `chroma_left_4` | `chromashift=cbh=-4:crh=-4` |
| `hqdn3d_light` | `hqdn3d=2:1.5:3:2.25` |
| `hqdn3d` | `hqdn3d=4:3:6:4.5` |
| `hqdn3d_strong` | `hqdn3d=8:6:12:9` |
| `hqdn3d_chroma` | `hqdn3d=2:6:3:9` |
| `atadenoise` | `atadenoise` |
| `fftdnoiz` | `fftdnoiz=sigma=4` |
| `bm3d` | `bm3d=sigma=4` |
| `nlmeans` | `nlmeans=s=3` |
| `deshake` | `deshake` |
| `levels` | `normalize=smoothing=30:independence=0` |
| `levels_cast` | `normalize=smoothing=30:independence=1` |

`bwdif` deinterlaces each frame; `band_8` and `band_12` black out the bottom sixtieth
or fortieth of the picture, where a VHS head-switching band sits; the two
`chroma_left` variants move the color planes 2 or 4 of their own pixels left, against
a color smear to the right; the `hqdn3d` family, `atadenoise`, `fftdnoiz`, `bm3d`, and
`nlmeans` are denoisers of rising cost (on the aged demo tape below, `bm3d` ran at
about half of real time and `nlmeans` at under a tenth); `deshake` steadies a shaking picture; `levels` stretches each frame's levels
and `levels_cast` does it per color channel, which also removes a color cast. The
`vidstab` stabilizer is not a candidate: it needs an `ffmpeg` built with libvidstab,
which a stock build lacks, so `deshake` is the built-in one.

Every `ffmpeg` and `ffprobe` pass is bounded by 120 seconds plus 60 per second of
excerpt: `nlmeans` measured 0.06x real time on SD video.

### The baseline

`--baseline` takes one filter chain that the left side, the unfiltered stills, and every
variant start from, so each page asks one question against the step before it: with
`--baseline bwdif=mode=send_frame:parity=auto:deint=all`, the `hqdn3d` variant's page
shows what the denoiser adds to the deinterlaced picture, not to the combed one.
Omitted, there is none and the run is as described above.

It is held to exactly the checks a variant's `filter` is (the length, one linear chain,
the allowlist, no option read from a file, `deshake` without its `filename`, and the
chain ending where it seems to), by the same code, and exits 2 naming `--baseline`
otherwise. A variant then runs after it: the timing and size passes join the two
with a comma, as `<baseline>,<filter>`, and the render runs the baseline before its
`split` and the variant on its branch after it. That join reads as the two checked chains one after the other, and as nothing else,
because neither may end inside a quote or on a backslash: if one could, `deshake=rx=8\`
then a variant `null=x:filename=f` would be read as `deshake` given a `filename` to
write.

The interlace verdict at the top still reads the clip, not the baselined picture: it is
the fact that says whether the tape needs deinterlacing at all, which a deinterlacing
baseline would hide. A second pass then runs the baseline, then `idet`, over the excerpt.
`ffmpeg`'s output stream gives the size of the picture after the baseline, and the idet
counts the frames it decodes to, since an allowed filter can change either (`crop`,
`pad` and `scale` the size; `fps`, or `bwdif` sending a frame per field, the count).
Those are the excerpt's size and frames from then on: the still picks, every video's
check, and the page's still sizes are against the baselined picture, so a baseline that
crops still passes its variants. That pass's idet verdict is recorded too, and says
whether the baseline left the picture progressive. A log giving no size or no idet
summary stops the run before anything is written, since every check would then be
against a guess (exit 1); a baseline that leaves no frame exits 2.

A baseline may grow the picture, or the frames it decodes to, only so far: a picture
more than 4 times the clip's width or height (`MAX_SIZE_FACTOR`), or more than 4 times
the excerpt's frames (`MAX_FRAMES_FACTOR`), exits 2 naming the cap, before anything is
written. Exactly 4 times is taken. Every later pass renders the baselined picture, both
sides of each video included, so without a bound a `scale=8000:6000` or an `fps=1000`
would have each variant render many times what is compared. A per-field `bwdif`
(twice the frames) and any crop or pad that fits stay well inside the caps.

A variant's timing pass runs the baseline and the variant together, so its speed is that
of the chain a cleanup would run, not of the variant alone.

### The folder it writes

A run claims a new `compare` folder under the clip's slug in the work folder, the next
free `compare-2`, `compare-3` when it is taken, and writes nothing elsewhere:

```text
work/<slug>/compare/
  compare.html          the page to choose by
  compare.json          the same results, for a program to read
  stills/
    original_01.png     the unfiltered stills, one per pick
    <name>_01.png       each passing variant's stills at the same picks
  videos/
    <name>.mp4          each passing variant's side-by-side video
```

Every file is written under a `.part` name and published under its final one by the
never-overwrite route (see *Folders*), a variant's stills before its video. The video
is H.264 at CRF 16, about 4 megabytes per second of grainy SD excerpt; the stills are
the lossless evidence, and the video is there to show motion. `compare.json` holds:

```json
{
  "schema": 2,
  "mode": "picture",
  "tool_version": "0.1.0",
  "clip": "<file name>",
  "start": 0.0,
  "seconds": 10.0,
  "fps": 29.97002997002997,
  "width": 720,
  "height": 480,
  "frames": 299,
  "picks": [50, 150, 249],
  "idet": {"tff": 280, "bff": 3, "progressive": 9, "undetermined": 7, "verdict": "interlaced"},
  "baseline": null,
  "original_stills": ["stills/original_01.png", "stills/original_02.png", "stills/original_03.png"],
  "variants": [
    {"name": "bwdif", "filter": "bwdif=mode=send_frame:parity=auto:deint=all",
     "status": "OK", "reason": null, "filter_seconds": 0.8, "realtime": 12.5,
     "stills": ["stills/bwdif_01.png", "stills/bwdif_02.png", "stills/bwdif_03.png"],
     "video": "videos/bwdif.mp4"}
  ]
}
```

`schema` is 2 in both kinds of run since `mode` was added: `picture` here, and `audio`
in an audio run (see *The audio folder and record*), so a program reads `mode` before
any other key. `frames` is the count the excerpt decodes to, the sum of the idet counts when they
were read. A failed variant has `"status": "FAIL"`, its `reason`, a null `video`, and a
null `filter_seconds` and `realtime`. Its `stills` are empty, unless another program
took one of its names while it was being published: then they list the stills already
published, and the page links them under the failure, so nothing in the folder goes
unlisted. The idet counts are null when no summary was read. `idet` is always the
clip's own. With a `--baseline`, `baseline` is
`{"filter": "<the chain>", "idet": {...}}`, the second block idet's counts and verdict
on the picture after it; `width`, `height` and `frames` are then that picture's, while
`fps` stays the clip's; and `original_stills` hold the baselined picture, under the
same names.

### Reading the page

Open `compare.html` from disk: like `report.html` it has inline CSS, no script, and no
external URL, and every value on it is escaped. At the top it gives the idet verdict
and its counts; an `undetermined` verdict says idet could not tell, so judge the
interlacing on the stills. On an `interlaced` excerpt every filter but `bwdif` sees combed frames,
so a denoiser is best judged after the deinterlacer: pass it as `--baseline`, and
the page names the baseline under the idet line, with idet's verdict after it and a
note that each speed includes the baseline, and
calls the left side `baseline` rather than `original`. Then each variant, in order, gives its name, its filter
string, and its speed (or `FAIL` and the reason), then each of its stills beside the
unfiltered, or baselined, still at the same frame. The stills are shown at their native pixel size
with `image-rendering: pixelated`, never smoothed, so grain, chroma bleed, and the
head-switching band look as they are; each links to its PNG. Below them a looping,
muted video plays the original and the filtered excerpt side by side. A filter worth
keeping removes the defect without smearing detail in motion, which the video shows
and the stills cannot; its speed says what it would cost over a whole tape.

### Comparing the sound

`compare --audio` compares the clip's first audio stream (`a:0`) instead of its
picture. It is a second kind of run, not an addition to the first: `--variants` and
`--baseline` then hold audio filter chains, held to the audio allowlist below, the run
writes audio players and no stills or videos, and `--stills` is ignored. The excerpt
(`--start`, `--seconds`), the work folder, the part files, the never-overwrite
publishing, the clip's fingerprint, the reading of a clip named `.mp4` as MP4 by every
probe and pass, the one-line reasons, and the timeouts are the picture run's, by the
same code. A run:

1. reads, with `ffprobe`, the clip's audio streams: the first one's sample rate and
   channel count, and how many there are. A clip with no audio stream exits 2 before
   anything is written, as does a `--start` at or past the clip's end. Only the first
   stream is compared; the page says so when there are more. Before anything is
   written, it sizes the run: 16-bit PCM at that rate and channel count, over the
   excerpt, for the original and each variant. A run that would write more than 2 GiB
   (`MAX_AUDIO_BYTES`) exits 2 with the estimate in MB, the rate, and the channels, since
   a crafted clip can claim up to 768 kHz and 64 channels; a shorter `--seconds` or fewer
   `--variants` brings it under. A 48 kHz stereo clip at the longest `--seconds` with
   the most variants writes well under a gigabyte. That estimate trusts the clip's
   audio timestamps, which `-t` cuts by and a crafted clip can squash, so every WAV is
   also capped as it is written, by `ffmpeg`'s `-fs` at its own estimate plus
   `WAV_MARGIN_BYTES` (512 KiB), which a file of the excerpt's own length never
   reaches. `ffmpeg` checks `-fs` between packets, so a part file may briefly run past
   the cap by up to one packet, which can be as large as the excerpt; a file that
   reached the cap was cut, or decoded past its cap, and is refused (steps 2 and 3), so
   no file kept reaches its cap, the original is no longer than the excerpt plus 0.1 s,
   and each variant is within 0.1 s of the original.
2. renders the excerpt's audio unfiltered (after the baseline, if any) to
   `original.wav` in the folder's `audio/`, reads its length, and measures its levels.
   The clip's probed length is its container's, which the picture can stretch past the
   end of the sound, so an excerpt inside the clip can still hold no audio: that exits
   2. So does an original that reached its size cap, checked before its length, and an
   original longer than the excerpt by more than 0.1 s: either way the clip's audio
   timestamps claim less sound than its packets decode to, and the excerpt cannot be
   cut safely. The size check is what catches a cut at a high byte rate, where the cap
   sits within 0.1 s of the excerpt's length. As these refusals are found only by
   rendering, after the folder is claimed, the part, the empty `audio/`, and the empty
   compare folder are removed first (a folder another program has written into is
   left as it is). Any other failure here stops the run (exit 1), as a failed
   unfiltered still does.
3. for each variant, in order: a **timing pass**, the baseline (if any) then the filter
   over the excerpt into `ffmpeg`'s null output, whose wall time gives the speed as in a
   picture run, taken over the original's measured length rather than the excerpt's, as
   a sound that ends inside the excerpt is shorter; the **render** to
   `audio/<name>.wav`; a check that the file is not empty, that it did not reach its
   size cap, and that its length, read by `ffprobe`, is within 0.1 s of the original's
   (`DURATION_TOLERANCE_S`), so the two players stay in step; then a **level pass**,
   `volumedetect` over the file, for its mean and peak level in dB.

A variant whose `ffmpeg` fails, that leaves its file empty or at its size cap, or whose
length moved past the tolerance (a filter that changes the tempo, trims, or pads) is recorded `FAIL` with
a one-line reason; its part file is removed, and the next variant runs. The level pass
fails nothing: when it fails, or reads no level, the variant still passes and its
levels are null in `compare.json` and `levels not read` on the page. The original's
levels are read the same way.

Every file is 16-bit PCM WAV (`pcm_s16le`) at the clip's own sample rate and channel
count, about 2 megabytes per 10 seconds of 48 kHz stereo. WAV is the lossless evidence,
as the PNG stills are: what is heard is the filter, not a second lossy codec. The rate
and channels are pinned on every render (`-ar`, `-ac`) because a filter may change
either: `loudnorm` otherwise writes 192 kHz, and the two players would differ in more
than the filter.

### The audio variants

A variant's `name` and `filter`, and `--baseline`, are held to the same checks as in a
picture run (the length, one linear chain, the chain ending where it seems to, no
option beginning with `/`), by the same code, against a second allowlist: the built-in
list's (`highpass`, `bandreject`, `afftdn`, `adeclick`, `adeclip`,
`loudnorm`, `dynaudnorm`) and `anull`, `aresample`, `lowpass`, `equalizer`, `volume`,
`acompressor`, `alimiter`, `agate`, and `speechnorm` (`ALLOWED_AUDIO_FILTERS`). Each was
checked in `ffmpeg -h filter=<name>` to take no path, but for `loudnorm`, whose
`stats_file` writes its measurements: like `deshake` in the picture list, it takes only
named options here, never `stats_file`. `arnndn` is not allowed, since its `model` reads a
file, and neither is a filter that changes the audio's speed or trims it (`atempo`,
`atrim`), which no cleanup needs. Neither list admits the other's names:
a picture filter under `--audio`, or an audio filter without it, exits 2 naming the
variant (or `--baseline`) and listing the filters the run allows. Omitted, the
built-in audio list, in this order:

| Name | Filter |
| --- | --- |
| `highpass_80` | `highpass=f=80` |
| `hum_60` | `bandreject=f=60:width_type=q:w=10,bandreject=f=120:width_type=q:w=10,bandreject=f=180:width_type=q:w=10` |
| `afftdn_light` | `afftdn=nr=6` |
| `afftdn` | `afftdn=nr=12` |
| `afftdn_strong` | `afftdn=nr=24` |
| `adeclick` | `adeclick` |
| `adeclip` | `adeclip` |
| `loudnorm` | `loudnorm=I=-16:TP=-1.5:LRA=11` |
| `dynaudnorm` | `dynaudnorm` |

`highpass_80` cuts handling rumble and wind below 80 Hz; `hum_60` notches mains hum at
60 Hz and its next two harmonics (a 50 Hz tape passes its own notches in `--variants`);
the three `afftdn` variants take tape hiss off in rising strength; `adeclick` repairs
dropout pops and `adeclip` clipped peaks; `loudnorm` evens the levels in one pass and
`dynaudnorm` with a moving gain. The `afftdn` variants act on noise near the filter's
default noise floor of -50 dB (its `nf` option): on a louder hiss they do almost
nothing, and a `--variants` entry with `nf` raised is the one to try. `anlmdn`, a
slower denoiser, is neither allowed nor a built-in: `ffmpeg` 9.0.2's `anlmdn` dies with
a segmentation fault or a trap on decoded samples, a memory-safety fault on the
untrusted clip, so it has no place on a list of filters checked safe. It may come back
only once the live suite passes with it on the installed `ffmpeg`.

Under `--audio`, `--baseline` is one audio chain that the left player and every variant
start from, joined as `<baseline>,<filter>` as in a picture run, and each variant's
speed includes it. An audio baseline has no measuring pass of its own, as a picture
baseline does: the original is rendered through it, and every variant's length is
checked against that, while every render pins the rate and channels.

### The audio folder and record

An audio run claims the next free `compare` folder as a picture run does, with one
subfolder:

```text
work/<slug>/compare/
  compare.html          the page to choose by
  compare.json          the same results, for a program to read
  audio/
    original.wav        the excerpt's audio, unfiltered (after the baseline, if any)
    <name>.wav          each passing variant's audio
```

`compare.json` holds:

```json
{
  "schema": 2,
  "mode": "audio",
  "tool_version": "0.1.0",
  "clip": "<file name>",
  "start": 2.0,
  "seconds": 4.0,
  "sample_rate": 48000,
  "channels": 1,
  "streams": 1,
  "baseline": null,
  "original": {"audio": "audio/original.wav", "seconds": 4.0, "mean_db": -13.3, "peak_db": -8.3},
  "variants": [
    {"name": "hum_60", "filter": "bandreject=f=60:width_type=q:w=10,bandreject=f=120:width_type=q:w=10,bandreject=f=180:width_type=q:w=10",
     "status": "OK", "reason": null, "filter_seconds": 0.05, "realtime": 80.0,
     "audio": "audio/hum_60.wav", "mean_db": -13.5, "peak_db": -9.0}
  ]
}
```

| Key | What it holds |
| --- | --- |
| `schema`, `mode` | `2` and `"audio"` |
| `tool_version`, `clip` | camsplit's version, and the clip's file name |
| `start`, `seconds` | the excerpt compared, in seconds, cut short at the clip's end |
| `sample_rate`, `channels` | the first audio stream's, which every file is written at |
| `streams` | how many audio streams the clip has; only the first is compared |
| `baseline` | the `--baseline` chain, or null |
| `original` | its file, its length in seconds as `ffprobe` read it, and its `mean_db` and `peak_db` |
| `variants` | per variant, in order: `name`, `filter`, `status` (`OK` or `FAIL`), `reason`, `filter_seconds` and `realtime` (the timing pass's wall time and speed), `audio` (its file), `mean_db`, and `peak_db` |

A failed variant has its `reason`, and a null `filter_seconds`, `realtime`, `audio`,
`mean_db`, and `peak_db`. A level that was not read is null for a passing variant or
the original too. Every path is relative to the compare folder.

### Reading the audio page

Open `compare.html` from disk: it keeps the picture page's contract (inline CSS, no
script, no external URL, every value escaped, relative links). Under the title it gives
the stream's rate and channels (`48000 Hz, 1 channel(s).`), with
`The clip has N audio streams; only the first is compared.` after them when there is
more than one; the baseline, when there is one; the span, the original's measured
length from the excerpt's start, so a sound that ends inside the excerpt shows its own
length; and a note that a
louder player tends to sound better whatever the filter did. Then each variant gives
its name, its filter string, and its speed (or `FAIL` and the reason), then two players
side by side: `original` (or `baseline`, with a baseline) on the left and `filtered` on
the right, each `<audio controls preload="metadata">`, with a link to its WAV and its
levels beneath, `mean -13.3 dB, peak -8.3 dB` or `levels not read`. No player autoplays
or loops, and with no script the two cannot be played in step: play one, then the
other. Compare the levels before trusting the ear: a variant that is only louder, or
quieter, is not a cleaner one.

### What it prints

One line per variant as it finishes, `OK <name> (<speed>x real time)` or
`FAIL <name>: <reason>`, then `-> <folder>`. A file-system error while one variant is
rendered or published (a full disk, a refused permission) fails that variant alone: the
rest still run, and `compare.json` and `compare.html` are still written. A reason is one line of whole words: for
a failed `ffmpeg`, its exit code and the first whole line of what it printed at the
`error` level (the idet pass and the size check read the `info` level, which they
need). A reason names files, never the folders they sit in: the clip's folder and the
compare folder are cut out of it, in the line and in `compare.json` alike, so an
output's path reads as `stills/<file>`, or `audio/<file>` in an audio run. A control
character in a reason or the folder (a C0 or C1 control, DEL, a Unicode line
separator) prints as a `\xNN` or `\uNNNN` escape, so a file name cannot forge a line
of the output. It exits 0 when every variant passed and 1 when any failed or the clip
changed during the run; a bad option, `--variants` or `--baseline` (a picture filter
under `--audio` and an audio filter without it among them), a missing program, or an
unusable clip exits 2; under `--audio` that includes a clip with no audio stream, an
excerpt holding no audio, an original that reached its size cap or is longer than its
excerpt (audio timestamps that do not match the decoded length), and a run whose
estimate passes 2 GiB. An audio run
prints the same
lines, one per audio variant (`samples/README.md` shows a whole run). The
`compare --help` output:

```text
usage: camsplit.py compare [-h] --input INPUT [--work WORK] [--start SECONDS]
                           [--seconds SECONDS] [--stills COUNT]
                           [--variants JSON] [--baseline FILTERS] [--audio]

Render an excerpt of a clip beside itself after each cleanup filter, as a
side-by-side video and stills, and time each filter, so the cleanup filters
can be chosen by eye. With --audio it renders the clip's sound instead, an
audio player per filter, so the audio filters can be chosen by ear. The clip
is only read; a failing filter is reported and the rest still run.

options:
  -h, --help          show this help message and exit
  --input INPUT       the clip to compare
  --work WORK         the work folder; omitted, the work folder beside the
                      clip's inputs folder (default: None)
  --start SECONDS     where the excerpt starts in the clip (default: 0.0)
  --seconds SECONDS   the excerpt's length, at most 120; cut short at the
                      clip's end (default: 10.0)
  --stills COUNT      stills per filter, 1 to 8, spread evenly over the
                      excerpt; --stills is ignored under --audio (default: 3)
  --variants JSON     a JSON list of {name, filter} objects, 1 to 32; omitted,
                      the built-in list (default: None)
  --baseline FILTERS  a filter chain, held to the variants' checks, that both
                      sides of every comparison start from (default: None)
  --audio             compare the clip's first audio stream instead of its
                      picture: an audio player per variant beside the
                      original's. --variants and --baseline then hold audio
                      filters; --stills is ignored under --audio (default:
                      False)

Prerequisites: ffmpeg and ffprobe on PATH, the ffmpeg built with libx264 for a
picture run (an --audio run encodes no video); compare exits 2 naming a
missing program. Everything goes to a new WORK/<slug>/compare folder
(compare-2 when compare is taken): compare.html, compare.json, stills/, and
videos/, or with --audio audio/ in place of both. Exits 1 when any filter
failed or the clip changed during the run.
```

## clean

`clean` runs every clip of a clips folder through one cleanup chain and writes the
cleaned copies, under the same file names, into a new folder beside it. It runs on the
clips a split made, never on a whole tape before the split: a denoiser or any temporal
filter would blur the cuts, flashes, snow and date stamp the split reads. The clips are
only read, each fingerprinted before anything is written and confirmed unchanged on
every way out.

```bash
camsplit.py clean --clips-dir work/<slug>/run-01/clips
```

`--clips-dir` names the folder. Its `.mp4` files are the clips, cleaned in name order;
every other entry is left alone and listed with its reason: a hidden file (such as a
volume's `._` sidecar), a `.part.mp4` an unfinished encode left, a subfolder, or any
other kind of file. A folder that does not exist or holds no clip is refused with exit
2, and so is a clips folder whose parent is an `inputs` folder or inside one, since the
cleaned copies go beside it. Every clip is read as MP4, its probe, `idet` pass and
encode all forcing the demuxer (`-f mp4`) whatever the file holds: a `.mp4` that is
really an `ffconcat` script, or any other format `ffmpeg` would recognize by its
content, fails as a clip rather than pulling in a file `clean` never listed. The demuxer
whitelist every read carries (see *Folders*) stands behind the forced demuxer.

### The chain

Each step is one option, in the order the steps run, and each takes only a whole number
in range or one of the listed words, so no text typed on the command line reaches
`ffmpeg` as filter syntax. The chain is built from those checked values alone.

| Step | Option | Default | Filter |
| --- | --- | --- | --- |
| Deinterlace | `--deinterlace {auto,on,off}` | `auto` | `bwdif=mode=send_frame:parity=<tff or bff>:deint=all,fps=<rate>` |
| Head-switching band | `--band-lines LINES`, 0 to 64 | `12` | `drawbox=x=0:y=ih-LINES:w=iw:h=LINES:color=black:t=fill` |
| Chroma shift | `--chroma-shift PIXELS`, 0 to 16 | `4` | `chromashift=cbh=-PIXELS:crh=-PIXELS` |
| Denoise | `--denoise {light,none}` | `light` | `hqdn3d=2:1.5:3:2.25` |

`0` turns the band or the chroma shift off, and `none` the denoiser; a chain with every
step off is `null`, which still re-encodes. The band is painted black over the bottom
`LINES` lines, where a VHS head switch leaves a ragged stripe; a value as tall as the
clip's picture fails that clip. The chroma shift moves the color planes left, back over
the detail a worn tape's color smears to the right of. The defaults were chosen by eye
on `compare` pages and calibrated across archival VHS tapes: 12 lines of 480 covers
measured 3 to 10 px head-switching bands with margin, a shift of 4 was judged against
2 and 6, and the light `hqdn3d` against stronger and chroma-heavy settings, which
gained nothing visible and risk color trails. Slower
denoisers (`bm3d`, `nlmeans`) are left out, at hours per tape, and so are auto levels
and stabilizing, which showed no gain.

**Deinterlacing is decided per clip.** Each clip is measured whole with `ffmpeg`'s
`idet` filter, in every mode, `off` included, so the record always holds the reading;
it costs one extra decode of each clip. Its verdict is read as `compare` reads one
(*compare*, step 1). With
`--deinterlace auto`, `bwdif` runs only on a clip that reads `interlaced`; a
`progressive`, `undetermined` or `unknown` reading leaves the clip as it is, since
deinterlacing a progressive picture softens it for nothing. `on` deinterlaces every
clip and `off` none, whatever idet read. The field order `bwdif` is told comes from
idet's counts, even when the verdict is not `interlaced`: bottom first when it read
more bottom-first frames than top-first, and top first on a tie or with no reading. A
clip cut and re-encoded carries no field order of its own, and `bwdif` told nothing
would assume top first; a grainy interlaced clip that idet reads `undetermined`, forced
with `--deinterlace on`, still gets the order most of its called frames showed. `send_frame` keeps one frame per frame, and `fps=<rate>` immediately after `bwdif` normalizes constant frame rate from the clip's probed rate so a dropped-frame VFR tail cannot stretch the last frame's duration.

### The encode

The video is encoded as `cut` encodes a clip: H.264 at `--crf` (default 18, 0 to 51)
and `--preset` (default `medium`), `yuv420p`, with `+faststart`. Every audio stream
comes through: filtered through the chosen audio chain by default (*The audio*, below),
or copied as it is, packet for packet, when `--no-audio` is passed; a clip
with no audio cleans too. Each clip is encoded into a `.part.mp4`
that `clean` created empty and exclusively, then probed: it must have the source's
width and height, sound when the source has it, and lie within one frame (plus 2 ms)
of its length. The source is confirmed unchanged, and only then is the part published
under the clip's own name, never over a file already there.

A clip whose probe, `idet` pass or encode fails, whose probed frame rate is not
positive (`ffprobe` can report `0/1`), whose result fails the probe, that
changed during its encode, or that meets a file-system error (a full disk, a refused
permission), is recorded `FAIL` with a one-line reason; its part file is
removed while it is still `clean`'s, never after it is handed to be published, and the
next clip runs. A part name another program already holds fails the
clip and is left as it is.

### The audio

By default (and with `--audio`), `clean` runs every audio stream of each clip through
one fixed chain, in this order, and encodes it as AAC at 192k, the format and bitrate
`cut` gives every clip, so a cleaned clip stays the size of its source and plays
everywhere (`--no-audio` copies every audio stream unchanged instead):

```text
aresample=async=1:first_pts=0,highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled
```

`aresample=async=1:first_pts=0` leads so audio PTS gaps from VHS digitizer captures are
padded with silence instead of shrinking the decoded stream and breaking A/V sync. An
80 Hz high-pass takes out rumble, `adeclip=w=15:o=50` repairs clipped peaks before the
denoiser changes the waveform (with a 15 ms window and 50% overlap so heavily saturated
audio stays faster than real time instead of stalling in `adeclip`'s default 55 ms / 75%
window), a medium `afftdn` takes the tape hiss down, and
`dynaudnorm` evens the volume last, so it lifts no noise already removed. The chain was
chosen by ear on two real tapes, one filter at a time against the original and then as
a whole, and holds the original's level. Hum notches, the declicker, lighter and
stronger hiss removal, and `loudnorm` were heard and left out; `loudnorm` made the
tapes about 13 to 22 dB louder, lifting the hiss with the voices. Every audio stream is
filtered, never the first alone, so no clip comes out with two treatments. The chain is
a plain flag, not text typed on the command line: a new chain is a code change with its
tests, as the picture defaults are. To judge a chain before cleaning with it, run
`compare --audio` on a moment of the tape (*compare*). The filtered clip is probed as a
copied one is: sound when the source has it, and a length within one frame (plus
2 ms) of the source's.

### The folder it writes

A run claims a new `clean` folder beside the clips folder, the next free `clean-2`,
`clean-3` when it is taken, so `work/<slug>/run-01/clips` cleans into
`work/<slug>/run-01/clean`, which a later stage reads exactly as it reads the clips
folder. It holds each cleaned clip under its source's name, and `clean.json`, written
last:

```json
{
  "schema": 2,
  "tool_version": "0.1.0",
  "source": "clips",
  "settings": {"deinterlace": "auto", "band_lines": 12, "chroma_shift": 4,
               "denoise": "light", "crf": 18, "preset": "medium",
               "audio": {"codec": "aac", "filter": "aresample=async=1:first_pts=0,highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled", "bitrate": "192k"}},
  "clips": [
    {"file": "<slug>_clip01.mp4", "status": "OK", "reason": null,
     "idet": {"tff": 3, "bff": 2810, "progressive": 40, "undetermined": 61,
              "verdict": "interlaced"},
     "deinterlace": {"applied": true, "parity": "bff", "why": "idet read it interlaced"},
     "filter": "bwdif=mode=send_frame:parity=bff:deint=all,fps=30000/1001,drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,chromashift=cbh=-4:crh=-4,hqdn3d=2:1.5:3:2.25"}
  ],
  "skipped": [{"file": "notes.txt", "reason": "not a .mp4 clip"}]
}
```

`source` is the clips folder's name. `settings.audio` is the AAC chain shown by default,
or, with `--no-audio`, `{"codec": "copy", "filter": null, "bitrate": null}`.
A failed clip has `"status": "FAIL"` and its
`reason`; its `idet`, `deinterlace` and `filter` are whatever was known when it failed,
each null before then.

### What it prints

One line per clip as it finishes, then one `SKIP <name>: <reason>` line per entry left
alone, then `-> <folder>`. A cleaned clip's line says what was done and why:
`OK <file> (bwdif <tff or bff>, from idet's counts)`, or `by default: idet's counts tie`
or `by default: no idet reading` in place of `from idet's counts` when top first was
the default, or `OK <file> (not deinterlaced: <why>)`, where `<why>` is the record's
`why`, such as `idet read it undetermined` or `--deinterlace off`. A failed clip's
line is `FAIL <file>: <reason>`. A reason is one line, worded as `compare` words one,
and names files only: the clips folder, the `clean` folder and the folder holding both
are cut out of whatever `ffmpeg` or `ffprobe` said, in the line and in `clean.json`
alike. A name, a reason or the folder holding a control character prints it escaped,
as `compare` prints one, so a clip named with a line break cannot forge a line. It exits 0 when every clip was cleaned and 1 when
any failed or changed during the run; a bad option, a missing program, or an unusable
clips folder exits 2. The `clean --help` output:

```text
usage: camsplit.py clean [-h] --clips-dir DIR [--deinterlace {auto,on,off}]
                         [--band-lines LINES] [--chroma-shift PIXELS]
                         [--denoise {light,none}] [--crf CRF]
                         [--preset PRESET] [--audio | --no-audio]

Clean each clip of a clips folder: deinterlace it when idet reads it
interlaced, mask the head-switching band along the bottom, shift the chroma
left, and take the grain down, re-encoding the video and filtering the audio
through the chosen audio chain unless --no-audio copies it unchanged. The
clips are only read; a clip that fails is reported and the rest still run.

options:
  -h, --help            show this help message and exit
  --clips-dir DIR       the folder of .mp4 clips to clean
  --deinterlace {auto,on,off}
                        bwdif per clip: auto when idet reads the clip
                        interlaced, or on, or off (default: auto)
  --band-lines LINES    lines of head-switching band to mask in black at the
                        bottom, 0 to 64; 0 masks none (default: 12)
  --chroma-shift PIXELS
                        pixels to shift the color left, 0 to 16; 0 shifts none
                        (default: 4)
  --denoise {light,none}
                        light runs hqdn3d=2:1.5:3:2.25; none runs no denoiser
                        (default: light)
  --crf CRF             x264 quality, 0 to 51: lower is better and larger
                        (default: 18)
  --preset PRESET       x264 speed preset, ultrafast to placebo: slower packs
                        smaller (default: medium)
  --audio               filter every audio stream through the chosen chain
                        (aresample=async=1:first_pts=0,highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled)
                        into AAC at 192k (default: True)
  --no-audio            copy every audio stream unchanged instead of filtering
                        it

Prerequisites: ffmpeg, built with libx264 and the aac encoder, and ffprobe on
PATH; clean exits 2 naming a missing one. The cleaned clips keep their names,
in a new clean folder beside the clips folder (clean-2 when clean is taken),
with clean.json beside them. Exits 1 when any clip failed or changed during
the run.
```

## keep

`keep` copies one or more chosen clip, categorized, or run files or folders out of a
camsplit `--work` area into `--dest`, preserving each `--from` path's relative structure
under `--work`, and then writes `.scratch-done` atomically at `--work`'s root so the work
area may be retired once idle. Pass `--no-retire` to copy without writing `.scratch-done`.

Every check runs before any folder is created or any file is copied: `--work` must be an
existing non-symlink folder; `--dest` must not be a symlink, an existing file, inside
`--work`, or inside an `inputs` folder; every `--from` path must exist inside `--work`
with no `..` escape and no symlink anywhere along the path or inside a copied folder; and
no target file may already exist in `--dest`. If any target already exists, `keep` exits
2 without copying anything or writing `.scratch-done`. Each file is published through the
same never-overwrite route as every other camsplit output, so a concurrent writer cannot
be overwritten either.

The `keep --help` output:

```text
usage: camsplit.py keep [-h] --work DIR --from PATH --dest DIR [--no-retire]

Copy one or more chosen clip, categorized, or run files or folders out of a
camsplit work area into a destination folder, preserving their relative paths
under --work. Refuses before writing anything if any target file already
exists or if any source escapes --work or follows a symlink.

options:
  -h, --help   show this help message and exit
  --work DIR   root of the camsplit work area
  --from PATH  chosen file or folder inside --work to keep; repeat for more
  --dest DIR   destination folder where keepers are copied
  --no-retire  copy keepers without writing .scratch-done at --work's root
               (default: False)

Prerequisites: none beyond Python. On success, writes .scratch-done at
--work's root so the work area may be retired once idle; pass --no-retire to
skip writing the marker.
```

## Folders

- `src/`: the modules every command shares. `cs_types.py` holds the frozen records one
  stage hands the next, `cs_errors.py` the error classes and their exit codes, and
  `cs_proc.py` every subprocess call, each under a timeout, and `ffmpeg_file`, which
  hands every path to `ffmpeg` and `ffprobe` as a `file:` URL, input or output, so a
  tape named `-x.mp4` or `concat:x.mp4` is read as the file it is, never as an option or
  another protocol. `cs_cuts.py` gives PySceneDetect the tape's absolute path for the
  same reason, since OpenCV reads its own input name. `cs_probe.py` reads an input's
  facts from `ffprobe`, and its `input_args` gives every `ffmpeg` and `ffprobe` read of
  a tape or clip, by every command, its input flags: the demuxer whitelist
  `FORMAT_WHITELIST`, the demuxers of the containers camsplit accepts
  (`-format_whitelist mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,dv`), and
  `-f mp4` for a file named `.mp4`. Unwhitelisted,
  `ffmpeg` reads a file as whatever format its content says, so a tape of any name that
  is really an `ffconcat` script would read the files it lists; under the whitelist it
  fails to open ("Format not on whitelist"). The cut detectors read the tape through
  PySceneDetect, whose OpenCV opens it with its own bundled FFmpeg, which never sees
  those flags, so `cs_opencv_open.py`, which opens every video a detector reads, sets
  `OPENCV_FFMPEG_CAPTURE_OPTIONS` to
  `format_whitelist;` and the same list for the detector's pass (`opencv_whitelisted`),
  and OpenCV's FFmpeg backend refuses an `ffconcat` script too. That option binds only
  the FFmpeg backend: PySceneDetect opens with `CAP_ANY`, so when FFmpeg refuses a file
  OpenCV tries its other backends, and its image reader would open a PNG named
  `still.mkv`, or `tape001.mkv` beside `tape002.mkv` as a numbered sequence, opening
  every numbered sibling (a FIFO among them would block the open for good). So both
  detectors first open the file through FFmpeg alone (`require_ffmpeg_open`) and refuse
  it, "FFmpeg cannot open it as a video", before any other backend sees it; as a
  backstop for a file swapped between the two opens they read only a capture OpenCV
  opened through its FFmpeg backend (`ffmpeg_backend_only`) and refuse any other
  before a frame is decoded; the
  `scenedetect` detector opens and runs its video the way `scenedetect.detect` does, so
  the check covers it as well. The `.wav` files `compare --audio` writes and reads back
  are its own, and are read as `-f wav`, outside the whitelist.
  `tests/test_cs_input_reads_scan.py` fails when an input under `src/` is opened without
  `input_args` ahead of it, after the input before it; a literal holding a `-show_`
  flag, `-count_frames`, `-count_packets` or `-read_intervals` is an `ffprobe` call; a
  file whose preceding flag cannot be read (a parameter, a call) is flagged; and each
  allowlisted function names how many reads it covers. `cs_synth.py` describes synthetic tapes (frames, audio, and ground
  truth) from a recipe `cs_recipe.py` parses out of `--recipe`, and `cs_synth_write.py`
  encodes one through `ffmpeg` and publishes it with its truth. `cs_analyze.py` runs one
  tape through every detector and `cs_decide.py`, and writes its run folder; each stage
  is a seam the tests replace. `cs_signals.py` writes and reads a run's `signals.json`,
  and `cs_replan.py` decides again from one. `cs_cut.py` encodes, confirms and publishes
  a plan's clips and its `splits.csv`. `cs_evaluate.py` locates hand clips in a tape and
  scores a plan against them, `cs_truth.py` reads a reviewed boundary list and scores a
  plan by it, `cs_match.py` holds the one-to-one pairing both use, and `cs_commands.py`
  holds every command's runner and help epilog, and the dispatch that `camsplit.py`
  hands the parsed command to (the parser and its options stay in `camsplit.py`, but for
  the stage commands'); `cs_stdio_path.py` finds the shared UTF-8 stdio library for it.
  `cs_categorize.py` runs `categorize`: `cs_categorize_inputs.py` finds its inputs,
  `cs_categorize_place.py` copies or links each clip, publishes its text record, and
  gives each read its own scratch folder,
  `cs_vote.py` votes each date, `cs_titles.py` reads the title overlay, `cs_transcribe.py`
  makes the transcript, and `cs_clip_txt.py` renders the text record;
  `cs_categorize_record.py` holds its settings and `categorize.json`, and
  `cs_categorize_cli.py` registers the command.
  `compare` keeps to modules of its own: `cs_compare_variants.py` holds the built-in
  variants, picture and audio, and parses and validates `--variants` and `--baseline`
  against the run's filter allowlist; `cs_compare_baseline.py` builds the pass measuring
  the picture after a baseline and reads it; `cs_compare.py` works out the excerpt, the
  still picks, the idet verdict, the one-line failure reasons, the checks on each
  rendered video, and every `ffmpeg` and `ffprobe` argv, all pure; `cs_compare_page.py`
  writes `compare.json` and `compare.html`; `cs_compare_parts.py` holds what both kinds
  of run share, the part files, their publishing, and the claimed folder; and
  `cs_compare_cli.py` holds the command's parser, its runner, and the picture run
  itself. An audio run has three more: `cs_compare_audio.py` works out the audio
  excerpt, reads the stream, length and level probes, checks each file's length, and
  builds every argv, all pure; `cs_compare_audio_page.py` writes its `compare.json` and
  `compare.html`; and `cs_compare_audio_cli.py` holds the audio run itself.
  `clean` keeps to modules of its own:
  `cs_clean.py` checks its settings and builds each clip's deinterlace choice, filter
  chain and `ffmpeg` argv, all pure; `cs_clean_run.py` runs a clips folder;
  `cs_poster.py` selects a representative poster frame and muxes it into the MP4 as an
  `attached_pic` stream; `cs_clean_record.py` writes `clean.json`; and `cs_clean_cli.py`
  holds the command's parser and its runner. `cs_names.py`, which both share, cuts folder
  paths out of a
  failure reason and escapes control characters in what is printed.
  `cs_stage_commands.py` adds `compare`'s, `clean`'s, `compile`'s, `keep`'s,
  `recategorize`'s, and `reclock`'s parsers, so `camsplit.py` makes one call for all six.
  The remaining `src/` modules group by responsibility:
  - Workspace, discovery, and options: `cs_area.py` enforces the `inputs` and `work`
    layout; `cs_discover.py` walks `--input-dir` folders recursively for tapes;
    `cs_scratch.py` handles scratch work-area routing, `.scratch-caches`, and
    `.scratch-done` markers; `cs_resume.py` detects completed `analyze` and `split` runs
    for `--resume`; `cs_options.py` defines decision and junk thresholds shared by
    `analyze`, `replan`, `reclock`, and `split`; `cs_command_help.py` holds command help
    text and epilogs; and `cs_progress.py` emits `--progress-lines` output.
  - Signal extraction and stamp reading: `cs_frames.py` decodes low-resolution frame
    features; `cs_audio.py` measures per-window loudness and spectral flatness;
    `cs_audio_step.py` computes log-STFT audio spectral step across candidate cuts;
    `cs_hold.py` measures picture hold per frame; `cs_motion_flow.py` measures
    flow-compensated motion residuals; `cs_pair_rule.py` implements the `pairs` cut rule;
    `cs_junk.py` classifies snow, blue, black, gray, unstable, and content frames;
    `cs_bits.py` packs small pictures eight pixels per byte; `cs_locate.py` locates the
    burned-in date stamp from persistent bright strokes; `cs_bootstrap.py` labels stamp
    cells from OCR; `cs_glyphs.py` and `cs_glyphs_verify.py` decode fixed-pitch glyphs
    and verify template purity; `cs_stamp.py` parses OCR date and clock text;
    `cs_clock.py` reads the stamp at `READ_FPS`; and `cs_clock_fallback.py` provides
    direct-OCR fallback for unreadable stretches.
  - Boundary rules, plans, and validation: `cs_ticks.py` evaluates clock trust and
    clock-breaking spans; `cs_days.py` evaluates trusted days and plausible-year
    filtering; `cs_marks.py` emits stamp `clock` and `date` boundaries; `cs_prune.py`
    applies snow-reading and junk pruning; `cs_revert.py` drops reverted stamp changes;
    `cs_misread.py` drops single-glyph clock misreads; `cs_flash.py` drops held flashes;
    `cs_motion.py` drops motion-explained cuts; `cs_hold_gate.py` applies the gap, cut,
    and date picture-hold boundary gates; `cs_snap.py` snaps `date` boundaries to the
    strongest change; `cs_clips.py` trims and numbers content spans into clips;
    `cs_json_check.py` provides shared strict JSON validators; `cs_plan_check.py`
    validates `plan.json` fields; and `cs_plan.py` reads and writes `plan.json` with
    bounded regular-file reads.
  - `categorize` helpers and local captions: `cs_categorize_types.py` holds frozen
    records between stages; `cs_categorize_tools.py` locates required programs and
    applies the transcript rule; `cs_categorize_resume.py` manages per-clip
    `progress.jsonl` checkpointing and `--resume` reuse; `cs_categorize_overrides.py`
    validates `--date-overrides` JSON files; `cs_categorize_validate.py` validates
    `--categorized-dir` and input paths; `cs_categorize_names.py` builds clean clip
    names (`--clean-names`) and mirrored `notes/` sidecar paths (`--separate-notes`);
    `cs_categorize_reread.py` samples extra frames for borderline date votes;
    `cs_ollama_server.py` manages the private
    loopback Ollama server; `cs_ollama_api.py` sends loopback-only caption requests; and
    `cs_scene.py` masks frames, prompts the vision model, and cleans the caption.
  - `recategorize`, `compile`, `keep`, `reclock`, and interactive review:
    `cs_recategorize.py`, `cs_recategorize_fs.py`, `cs_recategorize_plan.py`, and
    `cs_recategorize_cli.py` plan and
    apply in-place or `--out-dir` date overrides and year shifts without re-running OCR,
    captions, or transcription; `cs_compile.py`, `cs_compile_load.py`,
    `cs_compile_cards.py`, `cs_compile_media.py`, `cs_compile_poster.py`, and
    `cs_compile_cli.py` group dated
    clips, render date cards or corner overlays, and mux chronological day/month/year MP4
    compilations with chapters; `cs_keep.py` and `cs_keep_cli.py` copy chosen outputs out
    of `--work` without overwriting and write `.scratch-done`; `cs_reclock.py` and
    `cs_reclock_cli.py` re-run stamp location and clock reading on saved signals; and
    `cs_review.py` and `cs_review_edits.py` validate and apply boundary edits, clip
    rebuilds, and atomic plan/report saves.
  `cs_publish.py` publishes every output file and never overwrites one: the bytes are
  finished and synced under a temporary name, then hard-linked to the final name, which
  fails rather than replace a file already there. On a volume without hard links
  (exFAT, FAT) it creates the final name exclusively instead, so a name is never written
  over and a reader never sees half a file.
  `cs_report.py` writes a run's review page: `thumbs/` holds two `ffmpeg` frames around
  every boundary and every rejected candidate (`b01_before.jpg`, `r01_after.jpg`) and one
  at each edge of every dropped span (`d01_start.jpg`, `d01_end.jpg`), and
  `report.html` beside it links them relatively, with inline CSS and no external URL. An
  existing `thumbs/` or `report.html` is refused, never overwritten. An `ffmpeg` failure
  partway leaves a partial `thumbs/` that refuses the next attempt: move that run's
  `thumbs/` aside, or start a fresh run.
- `tests/`: the grouped suites, and `_fakes.py`, which writes stand-in programs into a
  test's own folder so no unit suite runs a real `ffmpeg`.
- `samples/`: the hand run (see *Samples*).

## Scratch folder

Finding the burned-in date stamp (`src/cs_locate.py`) and reading its clock
(`src/cs_clock.py`) work through image files, and the reader needs `tesseract` on
`PATH`. The files are the full frames searched for the stamp (`locate_NN.pgm`), one
black-on-white picture of each stamp line `tesseract` reads (`line_000001.pgm` and on),
the list file that hands every line picture to one `tesseract` call, and `clock.log`,
which says how many crops showed the stamp, which line holds the date and which the
clock, and which reader produced the readings. By default the image files are staged in an
ephemeral local temporary folder and only `clock.log` is copied into `.scratch/clock`
inside the run folder, avoiding gigabytes of cluster slack on ExFAT drives. Pass
`--keep-clock-scratch` to write and retain all raw crops in `.scratch/clock` for
inspection when debugging a misread clock. Mind its size: `tesseract`
reads at most `BOOTSTRAP_MAX` crops per tape (`src/cs_bootstrap.py`), two pictures each
for a two-line stamp.

The stamp is found without OCR, by the persistence of bright strokes (`src/cs_locate.py`).
In each of `LOCATE_SAMPLES` gray frames spread through the tape, a stroke pixel is one
brighter than the mean of its square neighborhood of radius `STROKE_RADIUS` by more than
`STROKE_CONTRAST`: a stamp's ink over its dark outline. Pixels within `EDGE_MARGIN` of an
edge never count, since tape edges carry bright lines, and pixels that are strokes in at
least the `RECUR_MIN` share of the frames grabbed recur. Recurring pixels are grown by
`GROW_Y` down and up and `GROW_X` across before they are joined into regions, so a stamp's
lines and its words a cell or two apart join one region, and only the region with the
most votes is the stamp. Recurring bright text that close to the stamp therefore merges
into its box; text farther off, or on screen in too few frames, is left out. The box is
that region's bounds padded by `PAD_Y` and `PAD_X`. Its level is what the reader bands
ink around, since stamps run from gray to white: the median gray, every frame's counted,
of the box pixels that are strokes in at least `STEADY_MIN` of the frames that show the
stamp, a frame showing it when it lights half the box's steady strokes. Counting only the
frames that show the stamp keeps the picture under a stamp on screen part of the time out
of the measure, and counting every such frame's gray keeps the stamp's soft rim in it: a
rim pixel is a stroke only over a dark picture, and measured only where it lit, the level
sat about ten gray levels high on a white stamp and the band missed the rim. Frames of
another size than the tape's are left out of every share, as a missing grab is. The
regions are joined by a flood fill in plain Python, one pixel at a time: quick at
standard definition, it can take seconds on a high-definition frame with many recurring
pixels.

The stamp is read by its own glyphs (`src/cs_clock.py`, `src/cs_glyphs.py`,
`src/cs_bootstrap.py`). Camcorder stamps are fixed-pitch, so the box is streamed two
crops a second at source resolution, and a crop shows the stamp when its strokes light
half of the box's steady strokes. Each such crop's ink is the band around the stamp's
level, after blending each row with the next; the crops are aligned for sideways drift,
and the text lines, the one pitch, and each line's phase cut every line into cells. A
text line is a run of rows whose mean ink is a large share of the brightest row's. A bar
font's uprights light far fewer pixels than its bars, so a glyph's top bars can form a
run too short to be a line, set apart from the rest by rows of uprights alone; such a
run joins a run beside it when every row between holds `LINE_UPRIGHT_SHARE` of the
brightest (`src/cs_glyphs.py`). Runs join one at a time, the more inked dip first, and
two full lines never join, so a short run between two lines joins one of them only.
`tesseract` reads each line of up to `BOOTSTRAP_MAX` crops spread across the tape, and
where a read holds a date, or a full clock with seconds and AM/PM, its characters label
the line's inked cells, but only when their counts match. Templates learned from those
labels decode every crop; the reader then retrains twice from lines that a neighboring
crop confirms (the same text, or a clock as far on as the crops are apart) and decodes
again, except that a retrained model lacking a character the one before it could read is
not taken. A character with fewer than `MIN_LABELS` labels has no template, so the lines
`tesseract` read holding it keep that read rather than decode as a lookalike (a 6 read as
an 8 would fake a clock jump). A line kind with fewer than `MIN_LABELS` labeled lines free
of such characters is too thin to train on: the `tesseract` reads are then the readings.
Each crop's stroke map and ink mask are kept packed, eight pixels to a byte, and the
`tesseract` pictures and drift-shifted masks are made as they are read (`src/cs_bits.py`),
so none of them is ever held for the whole tape at once.
`clock.log` says which reader ran and why, and counts the characters left untrained; it
holds counts and reasons only, never a character or a line of the stamp.

A stamp line is read as a date or as a clock (`src/cs_stamp.py`). Besides the month-name
and four-digit-year forms (`JUN 14 1997`), a date may be `M.D.YY`: three numbers joined
by `.`, `-`, `,` or a middle dot, each optionally with a space either side, the year
19YY from 70 up and 20YY below. Whether its first field is the month or the day is
settled once per tape: a reading whose second field is past 12 makes the tape month
first, and one whose first field is makes it day first only when no reading says month
first; a reading with both fields 12 or under follows the tape, month first when nothing
says otherwise. A clock is hours and minutes, with seconds and AM/PM when the stamp shows
them, on its own line. A clock written with a dot is taken only when
it is safe from a dotted date's fields, which would otherwise read as one.

## Plan file

`analyze` writes its decision for one tape to a `plan.json`, and `cut` applies it. You
may edit the file by hand between the two: delete a clip, or move a clip's `start`
or `end`. `src/cs_plan.py` publishes it through `cs_publish.py` (see *Folders*), so a
plan is never written over, and a reader never sees half of one. It validates every
field on load, so a bad edit stops with exit 2 naming the field and the clip's position
in the `clips` list; a key it does not know is refused too, except inside `settings`.
Clips are renumbered in start order on load, so a deleted clip leaves no gap in the
numbers. Clips may touch but not overlap, and no clip, boundary, or rejected time may lie
past the tape's duration. The layout:

```json
{
  "schema": 1,
  "tool_version": "0.1.0",
  "tape": {"name": "<file name>", "size": 0, "duration": 0.0, "head_sha256": "<hex>"},
  "slug": "<slug>",
  "stamp_box": [40, 400, 220, 60],
  "settings": {"decide": {}, "junk": {}, "cut_detector": "pairs", "cut_threshold": 3.0, "cut_pair_threshold": 6.0},
  "boundaries": [{"start": 0.0, "end": 0.0, "kind": "gap", "confidence": "high", "reason": ""}],
  "rejected": [{"t": 0.0, "reason": "clock continuous"}],
  "dropped": [{"start": 0.0, "end": 0.0, "reason": "0.4 s long, under --min-clip 1 s"}],
  "clips": [{"index": 1, "start": 0.0, "end": 0.0, "trim_head": 0.0, "trim_tail": 0.0, "flags": [], "first_stamp": "1997-06-14T15:41:07"}]
}
```

- `tape` identifies the tape the plan was made for. `head_sha256` is the SHA-256 of its
  first 16 MiB, or of the whole file when it is shorter. Before cutting, the size, the
  duration (to within one frame) and that hash must match, or the run stops with "plan is
  for a different tape"; the file name may differ.
- `slug` names every output file, so it holds only lowercase letters and digits in runs
  joined by single underscores.
- `dropped` lists each span left out of the clips for being shorter than `--min-clip`
  (see *Boundary kinds*). Like `rejected` it is a record, never cut by; a plan written
  before it existed has no such key and loads with none.
- `stamp_box` is the date stamp's region as x, y, width, and height in pixels, or `null`.
- `first_stamp` is the clip's first date stamp as `YYYY-MM-DDTHH:MM:SS`, or `null`. A
  clip whose stamp shows a date with no time readable has its first stable date alone,
  `YYYY-MM-DD`; a plan written before that form existed loads unchanged.
- `trim_head` and `trim_tail` are the seconds trimmed off the clip's ends; a hand-edited
  clip may omit them, and they default to 0. Together they may not exceed the clip.
- `flags` holds only flags camsplit itself writes, those in `cs_clips.CLIP_FLAGS`
  (`short`). An edit may remove one, but a plan holding any other is refused with exit 2
  naming the ones accepted: a flag reaches `splits.csv`, where free text could be a
  formula.

### Editing a plan

Edit `plan.json` in any text editor, then run `cut` with it. `cut` encodes the `clips`
alone; `boundaries`, `rejected`, and `dropped` record why the clips are where they are,
and are validated on load but never cut by, so they need no edit. Read the report first: it
shows a frame either side of every boundary and rejected cut, and both edges of every
dropped span.

- **Delete a clip** (a stretch of junk the rules kept, or a recording not worth keeping):
  remove its whole object from the `clips` list, minding the commas between the others.
  The rest are renumbered on load, so the clip files stay numbered without a gap.
- **Move an end** (a clip that runs a moment into the next recording): change its `end`,
  or its `start`, to the second it should stop or begin at. The new end must still lie
  after the start, within the tape, and not past the next clip's `start`. A moved edge is
  cut as written, so set `trim_head` or `trim_tail` back to 0 if the move leaves them
  larger than the clip.
- **Promote a rejected cut** (a cut the clock ticked on through, but which you can see is
  a real stop): end the clip at the rejected time, then add a second clip object that
  starts there and runs to the old end, with the next `index` (they are renumbered on
  load).

For example, this ends clip 2 of a plan half a second early, at 12.0 s instead of 12.5 s:

```json
{"index": 2, "start": 7.5, "end": 12.0, "trim_head": 0.0, "trim_tail": 0.0, "flags": [], "first_stamp": "1997-06-14T15:55:41"}
```

A mistyped edit stops `cut` with exit 2 naming the field, before anything is written.
Cutting an edited plan a second time writes `clips-2/` and `splits-2.csv` beside the
first, never over them.

## Boundary kinds

Each boundary in a plan has a kind and a confidence, and a reason in words. The options
named are `analyze`'s.

| Kind | Confidence | When |
| --- | --- | --- |
| `gap` | high | A junk run (a snow, blue, gray, or black field) of at least `--min-gap` between two recordings. The boundary spans the run, and no clip holds it. A black run shorter than `--fade-gap` that the clock ticks on through is a fade inside one recording instead, and a snow run the stamp's date is still read in, with no stamp change across it, is picture; both are rejected (below). |
| `cut+clock` | high | A hard cut with a clock jump, forward past `--jump-forward` or backward past `--jump-backward`, within `--clock-window` of it. |
| `cut+date` | high | A hard cut the clock cannot judge, with a different stable date on each side of it within `--clock-window`. |
| `cut` | medium | A hard cut with no clock reading on one side of it within `--clock-window`. The reason says the clock is unreadable, or `cut, date-only stamp` when neither side has a clock reading and a stable date lies on both sides and is the same, or on one side only: a date never rejects a cut. |
| `clock` | medium | A clock jump between two stable readings with no junk run and no other boundary between them, placed midway, for recordings joined without a visible cut. A jump one misread digit explains at a minute rollover or a whole number of days off (`--misread-digits`), or one the clock reverts within `--revert-window`, is rejected instead (below). |
| `date` | medium | A change of stable date with no junk run and no other boundary between the two readings, placed midway, or on the strongest picture change between them when one reaches `--date-snap-floor` (below). A clock boundary counts across the whole span of its own two readings, ends included, so one recording change never gives both, and a stamped reading that ends a clock pair also blocks a day pair that starts at it. A change of exactly one day on is treated as a recording running past midnight (not a boundary) when either reading has no clock time or the times fall in the `22:00` to `03:00` rollover window. A change the date reverts within `--revert-window` is rejected instead (below). |

A `date` boundary is only known to lie between two readings, the last of the old day and
the first of the new, and the real change is usually a cut too soft for the cut rule
(a blended frame), so the midpoint can sit seconds off it. When the `pairs` detector's
frame scores are in the signals, the boundary moves to the frame with the strongest change
strictly between the two readings (`src/cs_snap.py`). A frame's
strength is its change as a share of the threshold the cut rule holds it to: its
single-frame ratio over `--cut-threshold`, or the ratio of a pair it is the larger half of
over `--cut-pair-threshold`, a flash pair not counting, whichever is more; the thresholds
are the ones the analyze run recorded, so `replan` measures by them too. A frame
qualifies when its strength reaches `--date-snap-floor` (default 0.7), it is not a frame
the flash rule calls a flash or the motion rule calls motion (below), and no other
boundary, junk run, clock reading interval (a clock change dropped as reverted included)
or other date boundary lies under the minimum scene length of it, the cut rule's spacing;
the strongest wins, the earlier on a tie. So a date boundary never lands on a flash or
motion cut `rejected` lists. The boundary then sits at that
frame's time, as a `pairs` cut would, its reason ends `, at the strongest change`, and its
confidence stays medium. With no frame qualifying, no frame scores (`--cut-detector
scenedetect`), or `--date-snap-floor 0`, it stays midway. The default is calibrated by
replay on real tapes: the snaps that recovered a missed real boundary measured 0.72 to
0.83 of a cut, and those onto a not-real one at most 0.60.

A date is stable when it is the strict majority of the dates read within `--day-vote` of
it, at least two of them, so one misread date among agreeing neighbors is outvoted. The
default vote is long, chosen on the owner's tapes, so a run of misread dates lasting
several seconds is outvoted too; the same vote outvotes a recording too short to hold
the majority of its window, so such a recording's own date never shows, and a cut or a
gap has to mark it.

A hard cut is one PySceneDetect finds, or a junk run shorter than `--min-gap` (a glitch),
taken at its middle, unless `--glitch-support` drops it for want of a detector's cut near
it (below); candidates at most `--cut-merge` apart are one, and the merge chains,
so a run of candidates each that close to the last is one however long it lasts. A cut
inside a gap or the junk at either end of the tape, or within `--junk-edge` of one, is that
junk's own edge and is dropped silently. The rest that are not boundaries are listed in `rejected`:
`clock continuous` for a cut the clock ticks on through, and `at the tape's edge` for a
cut within `--junk-edge` of the tape's start or end; a clock jump one misread digit
explains, and a stamp that reverts (both below), list their marks there too.

A glitch is a cut candidate only when a detector's cut candidate (from `pairs` or
`scenedetect`) lies near it (`src/cs_prune.py`). On the owner's
tapes every real cut had a detector's candidate within a second, while 17 of 46 false
cuts came from glitches alone: a burst of strong-noise picture under `--min-gap`. The
candidates are merged first, glitches and detector cuts together, so a glitch still
chains the cuts either side of it into one. Then a merged cut
made only of glitches is dropped when no detector's candidate lies within
`--glitch-support` of the middle of any of them, ends included (default 1 s). Each
dropped one is listed in `rejected` at its earliest glitch, as `glitch, no detector cut
within <n> s`, unless a junk run absorbs it (as a cut there is dropped silently).
`--glitch-support 0`, or any negative value, keeps every glitch.

A one- or two-frame flash, or a jump in exposure, is no cut when the picture holds through
it (`src/cs_flash.py`). On the owner's tapes 21 false cuts were
such flashes, every one a `pairs` single-frame hit whose pair the flash guard had
already turned down, and the guard cannot simply be copied onto the single-frame rule: a
quarter of the real cuts have a skip score under their larger half too. What tells them
apart is the picture. The `pairs` scoring pass also measures, for each frame t, its
`hold`: the lowest Pearson correlation of frame t-3 against each of frames t-2 to t+2, on
a 96 x 64 gray thumbnail (`src/cs_hold.py`). A correlation ignores a change of brightness
or contrast, which is what a flash or an exposure jump is, so it stays high while the
same shapes stay in the same places, and falls when a cut puts others there. A `pairs`
candidate is dropped when the single-frame rule gives it and no unguarded pair does, its
pair's skip share (the skip score over the larger of the pair's two halves) is under
`--flash-skip-share-max` (default 0.885), and its `hold` is over `--flash-hold-min`
(default 0.734). Both defaults are calibrated midpoints: replayed on the owner's tapes at
the 96 x 64 thumbnail, no single-only, flash-guarded candidate of either verdict had a
skip share between 0.856 and 0.913, and under that, the highest real cut's hold was 0.613
and the lowest false cut's 0.855. The rule runs on the recorded frame scores at the cut
thresholds the run recorded, so `replan` can sweep both bounds without the tape.
Candidates are merged first, as for glitches: a merged cut loses its flashes only when every detector candidate
in it is such a flash, and is listed in `rejected` as `flash or exposure: picture holds
over <hold>, skip share under <share>`, the two bounds it was judged by, unless a junk run absorbs it. Any glitches merged with those flashes stay, as one cut, for
the glitch rule above to judge under its own reason, so `--glitch-support 0` still keeps
every glitch; a dropped flash supports no glitch. A merged cut with any other detector
candidate is kept whole. A candidate is found at its frame by its time; where two frames
share that time it is a flash only when both are. An unknown share or
`hold` keeps the cut, as do `--cut-detector scenedetect` (no frame scores) and a signals
file written before the rule (no `hold`). `--flash-skip-share-max 0`, or any negative
value, turns the rule off. Measuring `hold` added about 0.17 ms a frame to the scoring
pass on the synthetic demo tape, about a fifth of the pass.

A step in continuous picture is no cut when the picture's own motion explains it
(`src/cs_motion.py`): fast movement, or a stretch of tape damage the picture
moves through, changes most of the frame at once, so the `pairs` detector flags it, but
the frame after is the frame before moved. The `pairs` scoring pass measures, at each frame t the cut rule
makes a candidate (before the minimum scene length spaces them, at the run's own
thresholds), its `motion`: frame t-1 warped onto frame t by Farneback dense optical flow,
the mean absolute difference of the warped frame from frame t over that of the two frames
unwarped, on a half-size gray picture (360 x 240 on a 720 x 480 tape,
`src/cs_motion_flow.py`). Near 0 the flow explains the change; near or over 1 it does not.
A `pairs` candidate whose `motion` is at or under `--motion-residual-max` (default 0.8) is
motion and dropped. Replayed on the owner's tapes, the residual does not separate real
cuts from false ones: every real cut measured 0.908 or more, but 19 of the 24 false cuts
overlap them. Only 5 false cuts lay below the lowest real, the highest at 0.881; the
default keeps a 0.1 margin under the real cuts and drops the 4 of those 5 under 0.76. The
rule sits beside the flash rule and is judged the same way: a merged cut is dropped when
every detector candidate in it is a flash or motion, and is listed in `rejected` as
`motion: flow explains the change, residual at or under <bound>` when all were motion,
the flash reason when all were flashes, and both, joined by a semicolon, when it held some
of each, unless a junk run absorbs it. Its glitches are left to the glitch rule, and a
motion cut supports no glitch, as a flash does not. An
unknown residual keeps the cut: a frame whose two pictures are alike, a `replan`
candidate `analyze` measured no residual for, `--cut-detector scenedetect` (no frame
scores) and a signals file written before the rule (no `motion`).
`--motion-residual-max 0`, or any negative value, turns the rule off. The flow runs only
at candidates; the half-size picture taken every frame left the scoring pass's time on
the synthetic demo tape within its run-to-run spread, about 1.2 ms a frame. To measure
on the full decoded frame the pass turns PySceneDetect's own downscale off and repeats
it for the scores and the `hold`, which come out exactly as PySceneDetect's own
would.

A camera fading to black inside one recording leaves a short black run that no picture or
audio threshold tells apart from a short black gap between two recordings; only the clock
can. So a black run shorter than `--fade-gap` is judged like a cut, over its whole span:
when a stable clock reading lies within `--clock-window` before its start and another
within `--clock-window` after its end, with no jump between them, it is listed in
`rejected` at its start, as `black gap of <n> s, clock continuous`, and is not a gap. Its
frames stay inside the clip, it still absorbs the cuts at its own edges, so one fade is
one rejection, and the report's two frames show the picture going into the fade and the
fade itself. The fade dims the stamp with the picture, so the stamp may read only once in
the seconds before it; such a reading counts as stable when it ticks on with the readings
after the run, because a black run under `--fade-gap` lengthens by its own span how far
apart two readings may lie and still chain, while the tick tolerance stays the same.
Only a clock reading counts: on a tape whose stamp shows a date only, and
across a stretch with no reading on either side, a short black run stays a gap. Snow and
blue runs are never rejected this way. `--fade-gap 0` turns the rule off.

The strong-noise snow rule (`--snow-noise-strong`) also fires on panning or zooming
picture whose noise sits just over its line, long enough to be a gap. A real gap's field
carries no camcorder stamp: on the owner's tapes no reading parsed inside any real gap,
while most of the false ones still read the stamp's date, usually with no clock beside
it. So a snow run of at least `--min-gap` in which at least `--snow-stamp-readings`
readings (default 1) parse a date, with or without a clock, is not a gap
(`src/cs_prune.py`). A reading counts from the run's first sample up to, not
including, its end. Like a fade, it is listed in `rejected` at its start, as `snow gap of
<n> s with <k> stamp readings: picture, not snow` (`reading` for one), its frames stay
inside the clip and are not trimmed, and it still absorbs the cuts at its own edges, so
it cannot come back as a cut. That is why a run the stable stamp changes across stays a
gap however many readings parse in it: a stable clock jump within `--clock-window` of it,
or a clock jump or a date change (not a midnight) whose two readings lie either side of
it or on it, however far apart. Rejected, such a run would hide that change and join two
recordings into one clip. The rule judges snow runs only: blue and black runs stay gaps
however many readings parse in them (a short black one is still the fade rule's).
`--snow-stamp-readings 0`, or any negative count, turns the rule off.

Most false `clock` and `date` boundaries are a misread stamp that changes back: a digit
misread for some seconds, then read right again. A real camera stop never returns to the
earlier stamp within a minute without a cut or a gap between
(`src/cs_revert.py`). So two consecutive clock jumps, when the reading after the second
ticks on from the reading before the first, are both dropped; likewise two consecutive
changes of stable date, when the second returns to the date before the first, a change
of one day on included, though only the one back would have been a boundary. Both
need the whole stretch, from the last reading before the first change to the first
reading after the second, the longest the misread could have lasted, to be at most
`--revert-window` (default 60 s), and no gap, accepted cut (any `cut` kind) or, for a
date pair, kept `clock` boundary to lie on it. Pairs are matched like brackets: once an inner pair drops, the changes either side of it are consecutive, so an
alternating chain drops in pairs and leaves an odd last change standing, and a nested
misread drops whole. Each mark that would have been placed is listed in `rejected` at
its midpoint, its reason the boundary's own followed by `, stamp reverted within <n> s`;
a dropped clock pair still explains the date change at its own readings, so a misread
year on a stamped tape gives two rejections, not four. `--revert-window 0` turns the
rule off.

Other false `clock` boundaries are one glyph of the stamp misread and staying misread, so
the stamp never reverts: a minute's ones digit read 9 for 0 as the clock rolls over to a
new hour, say, or a one-digit day's blank tens position read as 1
(`src/cs_misread.py`). So a clock jump no cut claimed is no boundary when the
reading after it equals the reading before it, carried on by the tape time between them
within 1 s, in every date and time digit but at most `--misread-digits` (default 1) of
them, the digits that differ are not the seconds, and the jump has a misread's shape: the
clock carried on to the reading after is within 2 s of a new minute (:58 to :02), where a
minute digit is changing, or the jump is within 2 s of a whole number of days, as a
misread day or year digit is. The rollover counts only when both readings show their
seconds: a stamp without them is read as second 0, so it would always seem to be at a
rollover. The digits compared are the parsed stamp's year (its last two digits, whether
the stamp shows two or four), month, day, hour, and minute, in the 24-hour form, so on a
12-hour stamp the hour digits compared are not the glyphs on screen and a misread there
may count differently; the tape time is rounded to whole seconds and tried one second
either way, so a reading half a tick off still matches. A jump that differs in the
seconds alone is kept, since one glyph cannot explain it, and so is one digit off
mid-minute: a recording joined on after a pause of under about ten minutes in the same
hour differs in the minute's ones digit alone. The revert rule judges the clock jumps
first and this rule only the jumps it kept, so a misread that changes back is rejected as
a reverted pair. Each
misread jump is listed in `rejected` at its midpoint, its reason the boundary's own
followed by `, one digit misread` (`, <k> digits misread` when a larger
`--misread-digits` lets k digits go); like a reverted clock pair its reading interval
still explains the date change at its own readings, but unlike a kept `clock` boundary it
does not block a date revert across it. The default is calibrated
on the owner's tapes: every real clock jump on them differs in at least 2 such digits,
and the 3 false ones in exactly 1; the two minute misreads sat at
the rollover, the day misread within a second of whole days, and the nearest real jump
about 5 minutes from a whole day. `--misread-digits 0`, or any negative count, turns the
rule off.

Three picture-hold boundary gates reject false gaps, false unconfirmed cuts, and OCR
date flickers when per-frame `hold` scores are recorded:

- **Gap picture-hold gate:** a surviving gap whose peak-score frame within +/- 0.5 s has
  `hold` over `--gap-hold-max` (default 0.4) and peak content score under `--gap-score-max`
  (default 26.0) is picture, not a gap, and is rejected as `gap picture held`. Setting
  `--gap-hold-max` to 0 or less, or 1 or more, or `--gap-score-max` to 0 or less turns the
  rule off.
- **Combined picture-hold cut gate:** an unconfirmed `cut` boundary (never `cut+clock` or
  `cut+date`) whose peak-score frame within +/- 0.5 s has `hold` over `--cut-hold-max`
  (default 0.7) is rejected when either a high-score frame (at least 30.0) lies within
  +/- 5 s outside its +/- 0.5 s window (`picture held in burst`) or its 24-band log-STFT
  audio spectral step (`frames.audio_step`, optional in `signals.json`) is present and under
  `--cut-audio-step-min` (default 0.06, rejected as `picture and audio held`). Setting
  `--cut-hold-max` to 0 or less, or 1 or more, turns the rule off; setting
  `--cut-audio-step-min` to 0 or less disables only the audio check.
- **Date picture-hold gate:** a `date`-only boundary whose picture hold at the boundary
  time is over `--date-hold-max` (default 0.6) is rejected as an OCR flicker across a
  continuous shot (`, picture held`). Setting `--date-hold-max` to 0 or less, or 1 or
  more, turns the rule off. Plausible-year filtering (`--min-year`, default 1975;
  `--max-year`, default 0 for the current year) also drops out-of-range OCR year readings
  before date boundaries are formed.

A clip shorter than `--min-clip`, once its edges are trimmed, is dropped, but never
silently. It is not merged into a neighbor and not flagged, its picture is in
no clip, and the boundaries on either side of it stay in the plan. The clips after it are
numbered on without a hole. Each dropped span is recorded in `plan.json`'s `dropped` list
with its start, end, and a reason naming `--min-clip`, and `report.html` lists it in a
"Dropped spans" section with a frame at each edge. To keep such spans, run again with
`--min-clip 0`, which keeps every span of positive length. A span shorter than
`--short-clip` (default 2.0 s) whose trimmed content is at least 20% junk samples
(`SHORT_JUNK_SHARE_MIN`) is also dropped and listed in `dropped` rather than kept as a
short clip. A span shorter than `--short-clip` that is kept is flagged `short`.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success. |
| 1 | A run failed: a program it ran exited nonzero or timed out, an input changed during the run, or a clip `cut` encoded failed its duration or audio check. For `analyze` and `split`, any tape that printed `FAIL`, an unusable one included. For `evaluate`, a gating recall below `--min-recall`. For `categorize`, any clip that failed, or its own Ollama server that could not be stopped. For `compare`, any variant that printed `FAIL`. |
| 2 | A usage error, a required program missing from `PATH`, or an unusable input: for `cut`, a bad plan or a plan for another tape; for `analyze` and `split`, only before any tape is read (including missing both `--input` and `--input-dir`, `--recursive` without `--input-dir`, an `--input-dir` that is missing or holds no video tapes, or `--work` inside an `--input-dir`); for `evaluate`, also a hand folder with no clips, a hand clip that cannot be located, hand clips out of order or overlapping, neither `--hand-dir` nor `--truth`, or a reviewed boundary list that is malformed or for another tape; for `replan`, a signals file that is missing, malformed, or of an unknown schema, or a refused work folder (a file, one inside an input folder, or the signals file's own run folder); for `categorize`, a missing `whisper-cli` or model file under `--transcript`, a missing Ollama, models folder, or caption model under `--scene`, a hosted caption model, a clips folder with no plan or splits file to find, or any usage error listed under *categorize*; for `compare`, a malformed or refused `--variants` or `--baseline`, a baseline that leaves no frame or grows the picture or its frames past their caps, a `--start` at or past the clip's end, an excerpt with no whole frame or whose video decodes to none, or a refused work folder, and under `--audio` a picture filter in `--variants` or `--baseline` (or an audio filter without `--audio`), a clip with no audio stream, an excerpt holding no audio, an original that reached its `-fs` size cap or is longer than its excerpt (audio timestamps that do not match the decoded length), or a run whose estimate passes 2 GiB of audio. |

For `clean`, exit 1 is any clip that printed `FAIL` or changed during the run, and exit 2
is also a clips folder that is missing, holds no `.mp4` clip, or sits in an input folder.
For `reclock`, exit 1 is an `ffmpeg` or `tesseract` failure or an input that changed
during the run, and exit 2 is a missing or mismatched `--input` / `--signals` file or a
refused `--work` folder.
For `recategorize`, exit 1 is a file-system error while moving clips or writing sidecars,
and exit 2 is a missing or malformed `categorize.json`, an invalid `--overrides` or
`--shift` rule, a symlinked or escaping path, or an existing `--out-dir`.
For `compile`, exit 1 is an `ffmpeg` or `ffprobe` failure while probing, normalizing, or
muxing a compilation, and exit 2 is a missing or malformed `categorize.json`, no matching
dated clips, an incompatible stream set under `--normalize copy`, a symlinked or escaping
path, or an existing output file.
For `keep`, exit 1 is a copy or retire write failure, and exit 2 is a missing `--work` or
`--from` path, a source escaping `--work`, a symlink, or an existing destination file.

## Dock app

`dock/` is a macOS Dock app for everyday use with no command line: drop tapes, or a
folder of tapes, on its icon, and each tape is split into clips, optionally cleaned
(`off`, `video`, or `video+audio`), and then sorted by `categorize` into one work folder
named in its Settings window, where every option of `split` and `categorize` is set.
`dock/dock.md` covers what a drop runs, the settings, the finished row with its clip list,
Show clips, Open report, Review boundaries, Doctor, Setup models, and installing it.

## Review UI

`app/` holds the interactive boundary review UI (`app/web/`) and backend (`app/cs_app/`)
that **Camsplit**'s **Review boundaries** action serves on a local loopback browser page
without installing a second macOS app or Dock icon: it shows the frames around each
accepted and rejected boundary, turns boundaries off, deletes them, or promotes rejected
ones, and cuts the clips from the edited plan. `app/app.py` (`app/app.md`) also wraps the
same UI as an optional standalone macOS app.

## Samples

`samples/README.md` is a hand run anyone can repeat with no footage: `synth` writes the
built-in demo tape into a demo area under a fresh temporary folder, so nothing is written
into the repository, `split` analyzes and cuts it, and the README's tables give the four
clips, the three boundaries, and the one rejected cut the run must find, each within 0.25
s. It then sorts the clips with `categorize --no-transcript --no-scene`, which needs
neither Whisper nor Ollama, and lists the files the run folder must hold. Last it ages
the demo tape with `ffmpeg` (grain, a chroma shift, and a gray band along the bottom) and
runs `compare` on the aged clip, once over the built-in filters and once over two chroma
shifts with a `--baseline`. Then it ages the tape's sound (a faint hiss and a 60 Hz hum)
into a second copy and runs `compare --audio` on it over the built-in audio filters.
Beside it, `demo_recipe.json` is the demo recipe as `--recipe` JSON, `demo.truth.json` is
its ground truth, and `demo.categorize.txt` is one clip's expected text record;
`tests/test_cs_samples.py` holds each to what the code generates, and runs the README's
commands up to `categorize`. The aging and `compare` lines it checks as text and parses,
without running them, since `compare` renders every built-in filter.

`samples/clean.md` carries on from that run: it ages a copy of each demo clip the same
way and runs `clean` over them, then again with `--audio`, showing the lines each run
prints. `tests/test_cs_clean_samples.py` checks its lines as text and parses its two
`clean` lines; the live clean suite runs `clean` itself.
`tests/test_cs_samples_paths.py` reads every shell command line of every
`samples/*.md` and checks that each relative path it names exists in the folder the lines
run from, the root of the repository that holds camsplit, whether that is a larger
repository or camsplit's own. Its module docstring states which tokens count as paths.

## Tests

```bash
python test_camsplit.py
```

Run from the folder holding this file: `test_camsplit.py` folds every suite in `tests/`
into one run. Each shared library camsplit imports has one test file of its own beside
it, which runs that library's whole suite the same way. The unit suites fake every program on `PATH` through `tests/_fakes.py`. The live suites, which
render synthetic tapes and run the real `ffmpeg`, `ffprobe`, and `tesseract`, skip when
the programs they need are missing; the samples suite is one of them.

No unit suite reaches an Ollama server: the server's suite starts a fake `ollama` on its
own `PATH`, the client's suite answers from a loopback test double, and the caption and
run suites replace both. The live caption suite, `tests/test_cs_scene_live.py`, starts
camsplit's own server over the models folder named by `CAMSPLIT_OLLAMA_MODELS`, else
camsplit's default Ollama models folder, and captions one synthetic clip; it skips,
saying why, without `ffmpeg`, `ollama`, or the pulled model, and its first request loads
the model, which takes about a minute.

**Native-tool stress.** The calls that hand a program input camsplit did not make run
under a memory bound as well as a timeout, through `cs_proc.run_bounded`: `ffprobe`
reading a tape or clip (`cs_probe.PROBE_MEMORY_LIMIT`), `ffmpeg` grabbing stamp-location
frames (`cs_locate.LOCATE_MEMORY_LIMIT`), encoding cut clips (`cs_cut.ENCODE_MEMORY_LIMIT`),
and grabbing report thumbnails (`cs_report.THUMB_MEMORY_LIMIT`), `tesseract`
reading the stamp's line images (`cs_clock.OCR_MEMORY_LIMIT`) and a clip's frames for
its title (`cs_titles.OCR_MEMORY_LIMIT`), the title read's `ffmpeg` frame grab
(`cs_titles.FRAME_MEMORY_LIMIT`), the borderline date-vote re-read (`cs_categorize_reread.py`), the transcript's `ffmpeg` extract and
`whisper-cli` (`cs_transcribe.EXTRACT_MEMORY_LIMIT` and `WHISPER_MEMORY_LIMIT`), every
`ffmpeg` and `ffprobe` call of a picture `compare`, whose default runner is
`cs_compare_parts.run_compare` (`COMPARE_MEMORY_LIMIT`), with the clip probe of both
kinds of `compare` and of `clean`, the rest of `compare --audio`'s, through
`cs_compare_parts.run_compare_audio` (`COMPARE_AUDIO_MEMORY_LIMIT`), `clean`'s
`ffmpeg` calls, through `cs_clean_run.run_clean` (`CLEAN_MEMORY_LIMIT`), and `compile`'s
`ffprobe` and `ffmpeg` calls (`cs_probe.PROBE_MEMORY_LIMIT`,
`cs_compile_media.COMPILE_MEMORY_LIMIT`, and `cs_compile_poster.py`). The raw stream
`ffmpeg` decodes a whole tape into, its feature and stamp planes and its sound, is read
as it comes through `bounded_run`'s streaming entry point, under
`cs_proc.STREAM_MEMORY_LIMIT`. Past its bound a program's whole process tree is killed,
and the run fails as a timed-out one does, naming the bound. Each bound's comment
records the footprint it was set from, measured plainly and under macOS guard malloc.
The bound is watched on macOS and Linux only: on Windows each
bounded call is refused before it starts, and is reported as its program's failure.
There every tape's analysis fails, since it streams the tape's frames and sound;
`compare`, `compare --audio`, and `clean` cannot run, the clock-stamp reading and the
transcript fail, and every title read is recorded as failed.

Each bounded call is stress-tested under guard malloc over malformed synthetic inputs
where camsplit is developed; that stress harness and its tests are not shipped here.

## Limitations

- **The camera's clock can be wrong.** A clock set wrong, reset by a battery change, or
  never set still ticks on, so a `cut+clock` or `clock` boundary says only that the stamp
  jumped, not that the date it shows is true; `first_stamp` is what the camera showed. A
  clock set back by less than `--jump-backward`, or forward by less than `--jump-forward`,
  between two recordings reads as continuous, and a real cut there is rejected.
- **No stamp, no clock.** A tape recorded with the stamp off, or one whose stamp
  `tesseract` cannot read, has no clock readings: its hard cuts become `cut` boundaries
  of medium confidence, and recordings joined without a cut or a gap are not split.
- **The thresholds are calibrated on little footage**: the synthetic tape and four of the
  owner's tapes, three of them with a hand split to score against. The initial defaults
  matched 146 of 148 real recording changes in their reviewed boundary lists, with later
  picture-hold, motion, flat-gray gap, and held-date gates added to curb false boundaries.
  A tape unlike those may need the options moved; its report is where to check.
- **Gentle transitions are missed.** A recording change that ramps over more than two
  frames stays under both of the `pairs` detector's thresholds, and with no gap and no
  readable clock nothing else marks it. Lowering `--cut-threshold` finds more of them
  but multiplies the false cuts. A change over exactly two frames is what the pair rule
  is for; `--cut-detector scenedetect`, without it, misses those too.
- **A cut back to a near-identical picture is missed when it lands across two frames.**
  The pair rule's flash guard drops a pair whose second frame differs from the frame
  before the pair by less than the pair's larger half, which is what a one-frame flash
  looks like, so a two-frame change to a recording that looks like the one before is
  dropped as a flash. The same change in one frame is still found by the single-frame
  rule, which has no guard.
- **A misread date makes a `date` boundary.** A stamp that shows a date only gives no
  clock to check a reading against, so a run of misread dates that outlasts
  `--day-vote` reads as a change of date, and with no cut beside it, as a medium `date`
  boundary. The default `--day-vote` outvotes most such runs, and one whose date changes
  back within `--revert-window` drops both its marks to `rejected`; a misread run that
  outlasts both, or a misread date that never changes back, still gives a boundary. Read
  the report's `date` boundaries before cutting, and run again with a longer
  `--day-vote` or `--revert-window` if many remain, or a shorter `--day-vote` for a
  tape of very short recordings.
- **One misread stamp in real snow can join two recordings.** A snow gap in which
  `--snow-stamp-readings` readings parse a date is rejected as picture, and the veto that
  keeps it a gap needs the stable clock to jump or the stable date to change across it.
  So on a date-only tape, a real snow gap between two recordings of the same day, with
  one OCR false positive read in the snow, is rejected and the two recordings become one
  clip; only the gap's `rejected` entry shows it. Raise `--snow-stamp-readings` for such
  a tape, or read the `snow gap` entries in `rejected`.
- **A fade needs a read clock on both sides.** A short black run is rejected as a fade only
  when the clock reads within `--clock-window` before and after it. Where the fade dims
  the stamp below the reader's ink band for that whole window, or the stamp shows a date
  only, the fade stays a `gap` and splits its recording in two; the report's `gap`
  boundaries under `--fade-gap` are where to look.
- **`evaluate`'s weak-match warning cannot flag every foreign clip.** Its fingerprint is
  32 x 24 gray, which averages away everything a synthetic picture holds but its palette,
  so on synthetic tapes a clip from another tape of the same palette locates as well as
  one cut from this tape, and no threshold could tell them apart. It flags only a clip
  whose picture differs; real footage is where to re-measure it.
