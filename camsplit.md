# camsplit.py

`camsplit.py` splits a long home-video tape into standalone clips at every camera stop,
working offline. This version carries six commands: `synth`, which writes the synthetic
test tapes every stage is checked against; `analyze`, which finds every recording
boundary on a tape and writes the plan to cut it by, with a review page; `replan`, which
decides again from a run's saved signals; `cut`, which
encodes one clip per recording a plan names; `split`, which runs `analyze` and then
`cut` on each tape; and `evaluate`, which scores a plan against your own
hand-made split of the same tape, a reviewed boundary list for it, or both.

## Prerequisites

The Python release `requires-python` names in the `pyproject.toml` beside this file, and
its pinned `[project].dependencies`: PySceneDetect (the hard-cut detector), OpenCV (its
video backend, which also draws the synthetic date stamp), numpy, and PySceneDetect's own
requirements. The suites also need the pinned test extra, Hypothesis. The pins and the
license of each live in `pyproject.toml`, the one place they are kept.

The commands also need `ffmpeg` and `ffprobe` on `PATH`, and `analyze` and `split` need
`tesseract` as well; `cs_proc.require_tool` names a missing one and exits 2. `synth`,
`cut`, and `split` encode with `ffmpeg`'s `libx264` and `aac` encoders.

## Work area

camsplit works in an **area**: a folder holding an `inputs` folder with the tapes, and a
`work` folder it creates beside it. The area is the parent of the nearest folder named
`inputs` above a tape, and every output of a tape goes under `work/<slug>/run-NN/` there
(see *analyze* for the slug), or under `--work` when it is given:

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
        splits.csv
        evaluate.json       what evaluate scored, when it was run
      run-02/               the next run of the same tape
```

Two rules hold everywhere. **Inputs are only read**: no code path opens a tape or a hand
clip for writing, or moves, renames, or deletes one, and each run fingerprints its inputs
before and after and fails (exit 1) when one changed. **camsplit never overwrites and
never deletes**: a name already in use takes the next free number (`run-02`, `clips-2`,
`splits-2.csv`, `evaluate-2.json`), and a file another program claims mid-run is never
replaced. The only files camsplit removes are its own temporary files. So `.scratch/`,
which is kept for inspection, and every old run folder stay until you remove them
by hand.

## Usage

```bash
python camsplit.py --version
python camsplit.py --help
python camsplit.py synth --out demo.mp4
python camsplit.py analyze --input area/inputs/tape.mp4
python camsplit.py replan --signals area/work/tape/run-01/signals.json --work area/work
python camsplit.py cut --input area/inputs/tape.mp4 --plan area/work/tape/run-01/plan.json
python camsplit.py split --input area/inputs/tape.mp4
python camsplit.py evaluate --input area/inputs/tape.mp4 --hand-dir area/inputs/hand --plan area/work/tape/run-01/plan.json
python camsplit.py evaluate --input area/inputs/tape.mp4 --truth area/reviewed/tape.boundaries.json --plan area/work/tape/run-01/plan.json
```

Every argument is a named option, and `--help` shows each optional argument's default.
`COMMAND` names a subcommand, the way `git log` does. The `--help` output:

```text
usage: camsplit.py [-h] [--version] COMMAND ...

Split a long home-video tape into standalone clips.

positional arguments:
  COMMAND
    synth     write a synthetic test tape and its .truth.json
    analyze   find each tape's recordings; write its plan.json and report.html
    replan    decide again from a run's signals.json; write a new plan.json
    cut       encode one clip per planned recording; write splits.csv
    split     analyze each tape, then cut it into clips
    evaluate  score a plan against hand-split clips, a reviewed list, or both

options:
  -h, --help  show this help message and exit
  --version   show program's version number and exit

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

`analyze` runs every detector over each `--input` tape and decides where its recordings
begin and end: the junk fields (snow, blue, black) between recordings, the hard cuts
PySceneDetect finds, and the burned-in date stamp, read by its own glyphs with templates
`tesseract` labels (see *Scratch folder*). It writes
each tape's results to a new run folder, `WORK/<slug>/run-NN/`, where `<slug>` is the
tape's file name without its suffix, lowercased, with every run of other characters
made one underscore (`Family Tape 1.mp4` is `family_tape_1`), and `NN` is the next free number:

- `signals.json`, every signal the decision was made from (see *Signals file*), so
  `replan` can decide again without reading the tape. It is written before the
  decision, so a run that fails there still leaves it.
- `plan.json`, the decision (see *Plan file*), which `cut` applies and which may be
  edited by hand first. Its `settings` record every option the run used.
- `report.html` and `thumbs/`, the review page (see *Folders*).
- `.scratch/clock/`, the frames the stamp was searched in and read from (see *Scratch
  folder*).

`WORK` is `--work` when given, and otherwise the `work` folder beside the nearest
`inputs` folder above the tape. A tape under no `inputs` folder needs `--work`. A work
folder inside an input folder is refused, and every tape's work folder is checked, and
every program looked up, before any tape is read, so a usage error (exit 2) touches
nothing.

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
usage: camsplit.py analyze [-h] --input INPUT [--work WORK]
                           [--cut-detector {pairs,scenedetect}]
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
                           [--misread-digits COUNT] [--black-y-max VALUE]
                           [--flat-std-max VALUE] [--blue-u-min VALUE]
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
  --input INPUT         a tape to analyze; repeat for more
  --work WORK           the work folder; omitted, the work folder beside the
                        tape's inputs folder (default: None)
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

junk thresholds:
  --black-y-max VALUE   the highest mean luma a black field has (default:
                        36.0)
  --flat-std-max VALUE  the most luma spread a flat (generated) field has
                        (default: 10.0)
  --blue-u-min VALUE    the least mean U chroma a blue field has (default:
                        160.0)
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
                          [--misread-digits COUNT]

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

Prerequisites: none beyond Python; replan reads only the signals.json an
analyze run wrote, never the tape. The plan goes to a new WORK/<slug>/run-NN
folder, with no report.html: the report's thumbnails need the tape.
```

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
  `black`, and `unstable`, or `null` for picture; `cuts` every candidate the cut detector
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
  `decide` reads `frames` only to place a `date` boundary on its strongest change and
  to judge a `pairs` cut by the flash and motion rules.

## cut

`cut` applies one `--plan` to its `--input` tape: one `ffmpeg` re-encode per clip, H.264
video and AAC audio, starting at the clip's `start` and lasting to its `end`. The seek is
on the input side and the clip is re-encoded, so each cut lands on the frame. `start`
and `end` already exclude the trims (`trim_head` and `trim_tail` record what was taken
off); a hand-moved `start` or `end` is cut as written.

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

`split` takes every `analyze` option and every `cut` encoding option (`--crf`,
`--preset`, `--audio-bitrate`), and for each `--input` tape runs `analyze` into a new
run folder and then `cut` by the `plan.json` just written there, so the run folder ends
up holding the signals, the plan, the report, `clips/`, and `splits.csv`. Every program
and every work folder is checked before any tape is read, as for `analyze`. A tape that fails either
step prints `FAIL <tape>: <reason>` and the next tape still runs; a tape that passes
prints `OK <tape> -> <clips folder> (<n> clips)`. The exit code is 0 when every tape
passed and 1 when any failed.

The `split --help` output:

```text
usage: camsplit.py split [-h] --input INPUT [--work WORK]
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
                         [--misread-digits COUNT] [--black-y-max VALUE]
                         [--flat-std-max VALUE] [--blue-u-min VALUE]
                         [--snow-noise-strong VALUE] [--snow-noise-weak VALUE]
                         [--hiss-flatness-min VALUE] [--hiss-rms-db-min VALUE]
                         [--unstable-motion-min VALUE] [--crf CRF]
                         [--preset PRESET] [--audio-bitrate RATE]

Run analyze, then cut by the plan it writes, on each tape. Tapes are only
read; a tape that fails is reported and the rest still run.

options:
  -h, --help            show this help message and exit
  --input INPUT         a tape to analyze; repeat for more
  --work WORK           the work folder; omitted, the work folder beside the
                        tape's inputs folder (default: None)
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

junk thresholds:
  --black-y-max VALUE   the highest mean luma a black field has (default:
                        36.0)
  --flat-std-max VALUE  the most luma spread a flat (generated) field has
                        (default: 10.0)
  --blue-u-min VALUE    the least mean U chroma a blue field has (default:
                        160.0)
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
plan.json, and report.html, then cut's clips folder and splits.csv.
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

## Folders

- `src/`: the modules every command shares. `cs_types.py` holds the frozen records one
  stage hands the next, `cs_errors.py` the error classes and their exit codes, and
  `cs_proc.py` every subprocess call, each under a timeout, and `ffmpeg_file`, which
  hands every path to `ffmpeg` and `ffprobe` as a `file:` URL, input or output, so a tape
  named `-x.mp4` or `concat:x.mp4` is read as the file it is, never as an option or
  another protocol. `cs_cuts.py` gives PySceneDetect the tape's absolute path for the
  same reason, since OpenCV reads its own input name. `cs_probe.py` reads an
  input's facts from `ffprobe`. `cs_synth.py` describes synthetic tapes (frames,
  audio, and ground truth) from a recipe `cs_recipe.py` parses out of `--recipe`, and
  `cs_synth_write.py` encodes one through `ffmpeg` and publishes it with its truth.
  `cs_analyze.py` runs one tape through every detector and `cs_decide.py`, and writes
  its run folder; each stage is a seam the tests replace. `cs_signals.py` writes and
  reads a run's `signals.json`, and `cs_replan.py` decides again from one. `cs_cut.py` encodes, confirms
  and publishes a plan's clips and its `splits.csv`. `cs_evaluate.py` locates hand clips
  in a tape and scores a plan against them, `cs_truth.py` reads a reviewed boundary list
  and scores a plan by it, `cs_match.py` holds the one-to-one pairing both use, and
  `cs_commands.py` holds every command's runner and help epilog, and the dispatch that
  `camsplit.py` hands the parsed command to (the parser and its options stay in
  `camsplit.py`); `cs_stdio_path.py` finds the shared UTF-8 stdio library for it.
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
clock, and which reader produced the readings. They go in `.scratch/clock` inside the run
folder, each created exclusively, since a fresh run folder holds no file of that name.
The folder is kept for inspection: it shows what `tesseract` was given when a clock reads
wrong. camsplit never deletes it; it is yours to remove by
hand, with any old run folder, once a run is no longer needed. Mind its size: `tesseract`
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
| `gap` | high | A junk run (a snow, blue, or black field) of at least `--min-gap` between two recordings. The boundary spans the run, and no clip holds it. A black run shorter than `--fade-gap` that the clock ticks on through is a fade inside one recording instead, and a snow run the stamp's date is still read in, with no stamp change across it, is picture; both are rejected (below). |
| `cut+clock` | high | A hard cut with a clock jump, forward past `--jump-forward` or backward past `--jump-backward`, within `--clock-window` of it. |
| `cut+date` | high | A hard cut the clock cannot judge, with a different stable date on each side of it within `--clock-window`. |
| `cut` | medium | A hard cut with no clock reading on one side of it within `--clock-window`. The reason says the clock is unreadable, or `cut, date-only stamp` when neither side has a clock reading and a stable date lies on both sides and is the same, or on one side only: a date never rejects a cut. |
| `clock` | medium | A clock jump between two stable readings with no junk run and no other boundary between them, placed midway, for recordings joined without a visible cut. A jump one misread digit explains at a minute rollover or a whole number of days off (`--misread-digits`), or one the clock reverts within `--revert-window`, is rejected instead (below). |
| `date` | medium | A change of stable date with no junk run and no other boundary between the two readings, placed midway, or on the strongest picture change between them when one reaches `--date-snap-floor` (below). A clock boundary counts across the whole span of its own two readings, ends included, so one recording change never gives both, and a stamped reading that ends a clock pair also blocks a day pair that starts at it. A change of exactly one day on is a recording running past midnight and is not a boundary. A change the date reverts within `--revert-window` is rejected instead (below). |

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

A clip shorter than `--min-clip`, once its edges are trimmed, is dropped, but never
silently. It is not merged into a neighbor and not flagged, its picture is in
no clip, and the boundaries on either side of it stay in the plan. The clips after it are
numbered on without a hole. Each dropped span is recorded in `plan.json`'s `dropped` list
with its start, end, and a reason naming `--min-clip`, and `report.html` lists it in a
"Dropped spans" section with a frame at each edge. To keep such spans, run again with
`--min-clip 0`, which keeps every span of positive length. A span shorter than
`--short-clip` that is kept is flagged `short`.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success. |
| 1 | A run failed: a program it ran exited nonzero or timed out, an input changed during the run, or a clip `cut` encoded failed its duration or audio check. For `analyze` and `split`, any tape that printed `FAIL`, an unusable one included. For `evaluate`, a gating recall below `--min-recall`. |
| 2 | A usage error, a required program missing from `PATH`, or an unusable input: for `cut`, a bad plan or a plan for another tape; for `analyze` and `split`, only before any tape is read; for `evaluate`, also a hand folder with no clips, a hand clip that cannot be located, hand clips out of order or overlapping, neither `--hand-dir` nor `--truth`, or a reviewed boundary list that is malformed or for another tape; for `replan`, a signals file that is missing, malformed, or of an unknown schema, or a refused work folder (a file, one inside an input folder, or the signals file's own run folder). |

## Samples

`samples/README.md` is a hand run anyone can repeat with no footage: `synth` writes the
built-in demo tape into a demo area under a fresh temporary folder, so nothing is written
into the repository, `split` analyzes and cuts it, and the README's tables give the four
clips, the three boundaries, and the one rejected cut the run must find, each within 0.25
s. Beside it, `demo_recipe.json` is the demo recipe as `--recipe` JSON and
`demo.truth.json` is its ground truth; `tests/test_cs_samples.py` holds both to what the
code generates, and runs the README's commands.

## Tests

```bash
python test_camsplit.py
```

Run from the folder holding this file: `test_camsplit.py` folds every suite in `tests/`
into one run. Each shared library camsplit imports has one test file of its own beside
it, which runs that library's whole suite the same way. The unit suites fake every program on `PATH` through `tests/_fakes.py`. The live suites, which
render synthetic tapes and run the real `ffmpeg`, `ffprobe`, and `tesseract`, skip when
the programs they need are missing; the samples suite is one of them.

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
  owner's tapes, three of them with a hand split to score against. On those four the
  defaults match 146 of 148 real recording changes in their reviewed boundary
  lists, with 30 false boundaries. A tape unlike those may need the options moved;
  its report is where to check.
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
