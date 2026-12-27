# camsplit samples

A hand run of camsplit that anyone can repeat with no footage of their own: `synth`
writes the demo tape, 26.7 seconds of synthetic video with a burned-in date stamp, and
`split` finds its recordings and cuts it into clips. It needs `ffmpeg` (built with
`libx264` and the `aac` encoder), `ffprobe`, and `tesseract` on `PATH`, and an
interpreter holding the project's pinned `[project].dependencies`.

Four committed files go with the tape:

- `demo_recipe.json`, the built-in demo recipe (`cs_synth.DEFAULT_RECIPE`) written out as
  the JSON list `synth --recipe` takes. Passing it as `--recipe` gives the same tape as
  passing no recipe.
- `demo.truth.json`, the ground truth `synth` writes beside that tape: every clip, every
  boundary, the one rejected cut, and the trimmed junk. Its shape is in the docstring of
  `src/cs_synth.py`.
- `demo.boundaries.json`, a reviewed boundary list for the demo tape, as `evaluate
  --truth` reads one (its format is in `camsplit.md`, under *A reviewed boundary
  list*): the four candidate boundaries, three judged `assisted` and one `self`, with a
  stand-in `tape` block that the walk-through below fills in.
- `demo.categorize.txt`, the text record `categorize` writes for the demo's third clip,
  which the last section below checks a run against.

The suite `tests/test_cs_samples.py` checks that `demo_recipe.json` parses to the
built-in recipe and `demo.truth.json` is byte for byte what `synth` writes for it now,
that `demo.boundaries.json` is a valid list whose entries are the truth's boundaries and
its rejected cut, that `demo.categorize.txt` has the text record's six labeled lines,
and that the tables below state that truth. Where the three programs are on `PATH`, it
runs the commands below up to `categorize` through camsplit's own entry point and checks
the run against the tables. It also checks that `evaluate` prints the lines shown after
the tables, and that `categorize` makes the files and the text record its section shows.
The last five, which age the tape's picture and run `compare` twice, then age its sound
and run `compare --audio`, it checks only as text and through camsplit's parser:
rendering every built-in picture filter takes minutes.

## Run it

Run each block below from the repository root, one after another in the same shell: a
later block uses the variables an earlier one sets. Nothing is written into the
repository; the demo area is a fresh temporary folder. Name the interpreter that holds
the project's dependencies:

```bash
PY="$PWD/.venv/bin/python"
```

Make the demo area, `demo_area` inside a new temporary folder:

```bash
DEMO="$(mktemp -d "${TMPDIR:-/tmp}/camsplit.XXXXXX")/demo_area"
```

`synth` never creates its tape's folder (it exits 2 naming a missing one), so make the
area's `inputs` folder first:

```bash
mkdir -p "$DEMO/inputs"
```

Write the demo tape:

```bash
"$PY" camsplit.py synth --out "$DEMO/inputs/demo.mp4"
```

`synth` prints the tape's path and writes `$DEMO/inputs/demo.truth.json` beside it, the
same bytes as the committed `demo.truth.json`. Then split it:

```bash
"$PY" camsplit.py split --input "$DEMO/inputs/demo.mp4"
```

`split` prints `OK <tape> -> <clean folder> (4 clips)` (or `<clips folder>` with
`--no-clean`) and exits 0. Passing
`--input-dir "$DEMO/inputs"` (with `--recursive` for nested folders) discovers every tape
in the folder and gives the same result; outside an `inputs` folder, `--input-dir` defaults
to a sibling `<folder>-work` (or the configured scratch work area) with no `inputs` folder
name required. The tape's area is `$DEMO`, the parent of its `inputs` folder, so everything
lands in `$DEMO/work/demo/run-01/`: `signals.json`, `plan.json`, `report.html` with its
`thumbs/`, the four clips in `clips/`, `splits.csv`, cleaned copies in `clean/` (video and
audio by default; pass `--no-clean` to skip), and `.scratch/clock/`, the clock log. A
second `split` takes `run-02`.

## Check it

Open `$DEMO/work/demo/run-01/report.html` for the boundaries and the rejected cut with
a frame either side, and compare `$DEMO/work/demo/run-01/splits.csv` (the clips) and
`$DEMO/work/demo/run-01/plan.json` (the boundaries and the rejection) with
`demo.truth.json`. The tables below are the truth, in
seconds from the tape's start. Each time the run finds lies within 0.25 s of it: the
detectors read the tape at fixed steps, so a gap's edge or a cut can land a frame or a
step late.

### Clips

| Clip | Start | End | Flags |
| --- | --- | --- | --- |
| 1 | 1.5 | 7.5 | |
| 2 | 7.5 | 12.5 | |
| 3 | 14.5 | 23.5 | |
| 4 | 23.5 | 24.7 | `short` |

The leading 1.5 s of snow and the trailing 2.0 s of snow are trimmed. Clip 4 lasts 1.2 s,
under the 2.0 s `--short-clip` default, so it is flagged `short` (in `splits.csv`'s
`flags` column too) and kept.

### Boundaries

A cut has one time, so its start and end are the same.

| # | Kind | Start | End |
| --- | --- | --- | --- |
| 1 | `cut+clock` | 7.5 | 7.5 |
| 2 | `gap` | 12.5 | 14.5 |
| 3 | `cut+clock` | 23.5 | 23.5 |

Boundaries 1 and 3 are picture cuts where the date stamp also jumps (by about 14
minutes, and by about 9 months). Boundary 2 is the 2.0 s blue field between clips 2 and 3.

### Rejected

| # | At | Reason |
| --- | --- | --- |
| 1 | 19.5 | `clock continuous` |

At 19.5 s the picture changes but the stamp ticks on from 19:25:45 without a jump, so
the cut is rejected and its two recordings stay one clip, clip 3.

## Score it against a reviewed list

`evaluate --truth` scores the plan against `demo.boundaries.json`. A list must carry
its tape's size and SHA-256, and the demo tape's bytes depend on the `ffmpeg` build
that wrote it, so the committed list holds a stand-in `tape` block. Make a folder
beside the inputs for the list, as a real list is kept:

```bash
mkdir -p "$DEMO/reviewed"
```

Copy the list there with the `tape` block filled in from the tape just written:

```bash
"$PY" -c 'import hashlib, json, pathlib, sys; tape, src, out = map(pathlib.Path, sys.argv[1:]); doc = json.loads(src.read_text(encoding="utf-8")); data = tape.read_bytes(); doc["tape"] = {"name": tape.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}; out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")' "$DEMO/inputs/demo.mp4" samples/demo.boundaries.json "$DEMO/reviewed/demo.boundaries.json"
```

Then score the plan by it:

```bash
"$PY" camsplit.py evaluate --input "$DEMO/inputs/demo.mp4" --truth "$DEMO/reviewed/demo.boundaries.json" --plan "$DEMO/work/demo/run-01/plan.json"
```

It prints these lines, with `$DEMO` spelled out, and exits 0:

```text
truth list demo.boundaries.json: recall 1.00 (2 of 2 real entries matched)
false boundaries: 0, doubtful: 1, unjudged: 0
wrote $DEMO/work/demo/run-01/evaluate.json
```

Both `real` entries, at 7.5 s and 12.5-14.5 s, are matched. The `likely` entry at
23.5 s is matched too, so its boundary is doubtful: it counts neither for nor against
the plan until you confirm it. The `not_real` entry at 19.5 s is the rejected
cut, and since the plan holds no boundary there it costs nothing; a boundary on it
would count as false. `$DEMO/work/demo/run-01/evaluate.json` holds the same score, with
`"hand": null`, since no hand clips were given.

## Sort the clips by their date

`categorize` copies each clip into a dated or undated folder by the date its stamp
reads, and writes a text record beside each copy. The `--no-transcript` and `--no-scene`
options turn the spoken-word transcript and the scene caption off, so this run needs
neither Whisper nor Ollama, only the programs the rest of this run uses. Run it on the
clips `split` made:

```bash
"$PY" camsplit.py categorize --clips-dir "$DEMO/work/demo/run-01/clips" --no-transcript --no-scene
```

It prints one `OK` line per clip, then the total, and exits 0. The demo's four clips
carry four trusted dates, so every copy goes under `by_year/` and none under
`undated/`. The run folder is `$DEMO/work/categorized/run-01/`, made under the same
`work` folder as the tape's own, and holds exactly these files:

```text
by_year/1997/1997-06-14_1541_demo_clip01.mp4
by_year/1997/1997-06-14_1541_demo_clip01.txt
by_year/1997/1997-06-14_1555_demo_clip02.mp4
by_year/1997/1997-06-14_1555_demo_clip02.txt
by_year/2001/2001-12-12_1925_demo_clip03.mp4
by_year/2001/2001-12-12_1925_demo_clip03.txt
by_year/2002/2002-09-02_2139_demo_clip04.mp4
by_year/2002/2002-09-02_2139_demo_clip04.txt
categorize.json
```

`demo.categorize.txt` is the expected text record of clip 3, the one that holds the
rejected cut, so it is one clip with one date. Compare it with
`$DEMO/work/categorized/run-01/by_year/2001/2001-12-12_1925_demo_clip03.txt`. The span
times on its first line and the reading counts on its second follow the detectors, so
they may differ a little from your run; everything else must match. Of its six lines,
the `Scene:` and `Transcript:` lines read `not made (--no-scene)` and `not made
(--no-transcript)`, since this run turned both off. `categorize.json` holds the
settings, each input's fingerprint, and one row per clip. The suite checks the file list
and the record the same way as the tables above, masking the span times and the
reading counts.

Clip 4 is the thin one: it lasts 1.2 s, and its date is trusted on exactly 3 stamp
readings, the fewest `categorize` accepts. A detector drift that moves its start past
about 23.5 s leaves it 2, which flags it `low-confidence` and sends it to `undated/`,
so the file list above fails loudly.

## Compare cleanup filters on an aged copy

`compare` renders an excerpt of a clip before and after each candidate cleanup filter,
so the filters can be chosen by eye. The demo tape is clean, so first age a copy of it
the way a worn VHS tape looks: grain in every plane, the color planes shifted right,
and a gray head-switching band along the bottom. The copy goes beside the tape, in the
area's `inputs` folder:

```bash
ffmpeg -v error -nostdin -n -i "$DEMO/inputs/demo.mp4" -vf "noise=c0s=12:c0f=t+u:c1s=24:c1f=t+u:c2s=24:c2f=t+u,chromashift=cbh=3:crh=3,drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=gray:t=fill" -an -c:v libx264 -crf 18 -pix_fmt yuv420p "$DEMO/inputs/demo_aged.mp4"
```

Then compare the built-in filters over 4 seconds of it, from 2 s in:

```bash
"$PY" camsplit.py compare --input "$DEMO/inputs/demo_aged.mp4" --start 2 --seconds 4
```

It prints one `OK <name> (<speed>x real time)` line per filter, sixteen in all, then
`-> $DEMO/work/demo_aged/compare`, and exits 0. It takes a few minutes, most of them
`nlmeans`, which runs at under a tenth of real time, and the folder holds about 250
megabytes of video. Open `$DEMO/work/demo_aged/compare/compare.html`. The idet verdict
at the top reads `undetermined`: the grain leaves idet unable to call a single frame
either way, so judge the interlacing on the stills. On the stills, `chroma_left_2` and `chroma_left_4` pull the color back toward its
edges (the copy was shifted by 3, so neither is exact), `band_8` covers the gray band
and `band_12` covers it with room to spare, and the denoisers take the grain off in
rising strength and cost. A second `compare` writes `compare-2` beside the first.

To judge each step against the one before it, give the chosen steps as a baseline and
only the next question as variants. This compares two chroma shifts on the picture
after deinterlacing and masking the band:

```bash
"$PY" camsplit.py compare --input "$DEMO/inputs/demo_aged.mp4" --start 2 --seconds 4 --baseline "bwdif=mode=send_frame:parity=auto:deint=all,drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=black:t=fill" --variants '[{"name": "chroma_left_2", "filter": "chromashift=cbh=-2:crh=-2"}, {"name": "chroma_left_4", "filter": "chromashift=cbh=-4:crh=-4"}]'
```

It prints `OK chroma_left_2` and `OK chroma_left_4` lines, then `->` and the next free
compare folder (`compare-2` after the run above), and exits 0, in well under a
minute. The page names the baseline under the idet line, with idet's verdict on the
picture after it (`progressive` here, where the grainy source read `undetermined`), and
the left of every pair
is the deinterlaced, masked picture, so the band is already black on both sides.

## Compare cleanup filters on the sound

`compare --audio` does the same for the clip's sound: it renders the excerpt's audio
before and after each candidate audio filter, so the filters can be chosen by ear. The
demo tape's sound is clean too (a steady tone under each recording), so first make a
copy whose sound has aged: a faint white hiss and a 60 Hz mains hum mixed under it,
the picture copied as it is. The copy goes beside the tape, and `-n` refuses to write
over one already there:

```bash
ffmpeg -v error -nostdin -n -i "$DEMO/inputs/demo.mp4" -filter_complex "anoisesrc=color=white:amplitude=0.006:sample_rate=48000[hiss];sine=frequency=60:sample_rate=48000,volume=0.5[hum];[0:a][hiss][hum]amix=inputs=3:duration=first:normalize=0[aged]" -map 0:v -map "[aged]" -c:v copy -c:a aac "$DEMO/inputs/demo_noisy.mp4"
```

Then compare the built-in audio filters over the same 4 seconds:

```bash
"$PY" camsplit.py compare --input "$DEMO/inputs/demo_noisy.mp4" --start 2 --seconds 4 --audio
```

It prints one `OK <name> (<speed>x real time)` line per audio filter, nine in all, from
`OK highpass_80` to `OK dynaudnorm`, then `-> $DEMO/work/demo_noisy/compare`, and exits
0, in a few seconds. The folder holds `compare.html`, `compare.json`, and `audio/`
with `original.wav` and one WAV per filter, each 4 seconds of 48 kHz mono, about 4
megabytes in all. Open `$DEMO/work/demo_noisy/compare/compare.html`: under its title
it reads `48000 Hz, 1 channel(s).`, and each filter has two players, `original` and `filtered`,
with the mean and peak levels under each. Play one, then the other. The excerpt is the
first recording's tone: `hum_60` takes the low hum out and leaves the tone and the hiss,
`highpass_80` only softens the hum (60 Hz is just under its cutoff), and the three
`afftdn` variants thin the hiss in rising strength. `loudnorm` plays about 2 dB quieter
than the original, which its levels show: judge it by its hiss and hum, not its volume.
The rest change little on a tape with no clicks, clipping, or uneven levels. The hiss
is kept faint on purpose: the `afftdn` built-ins act on noise near the filter's default
floor (see *Comparing the sound* in `camsplit.md`).

## Clean, re-date, and compile

- `clean.md` beside this file carries on from this run: it ages a copy of each demo clip
  the same way, then runs `clean` over them with the default chain (and again with
  `--no-audio`).
- `recategorize.md` carries on from `$DEMO/work/categorized/run-01`: it previews and
  applies a year shift with `recategorize` without re-running Whisper, Ollama, Tesseract,
  or `clean`.
- `compile.md` carries on from `$DEMO/work/categorized/run-01`: it merges the dated demo
  clips into chronological day and year MP4 compilations with `compile`.
