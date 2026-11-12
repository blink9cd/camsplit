# camsplit samples

A hand run of camsplit that anyone can repeat with no footage of their own: `synth`
writes the demo tape, 26.7 seconds of synthetic video with a burned-in date stamp, and
`split` finds its recordings and cuts it into clips. It needs `ffmpeg` (built with
`libx264` and the `aac` encoder), `ffprobe`, and `tesseract` on `PATH`, and an
interpreter holding the project's pinned `[project].dependencies`.

Three committed files describe the tape:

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

The suite `tests/test_cs_samples.py` checks that `demo_recipe.json` parses to the
built-in recipe and `demo.truth.json` is byte for byte what `synth` writes for it now,
that `demo.boundaries.json` is a valid list whose entries are the truth's boundaries and
its rejected cut, and that the tables below state that truth. Where the three programs
are on `PATH`, it runs the commands below through camsplit's own entry point, checks the
run against the tables, and checks that `evaluate` prints the lines shown at the end.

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
DEMO="$(mktemp -d)/demo_area"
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

`split` prints `OK <tape> -> <clips folder> (4 clips)` and exits 0. The tape's area is
`$DEMO`, the parent of its `inputs` folder, so everything lands in
`$DEMO/work/demo/run-01/`: `signals.json`, `plan.json`, `report.html` with its
`thumbs/`, the four clips in `clips/`, `splits.csv`, and `.scratch/clock/`, the frames
the date stamp was read from. A second `split` takes `run-02`.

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
