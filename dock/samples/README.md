# Dock job samples

A hand run of the Dock app's job commands that anyone can repeat with no footage of
their own: camsplit's `synth` writes its demo tape, and `dock.py run` splits it and sorts
its clips, as the app does for each tape dropped on it. It needs what camsplit's own
samples need (`ffmpeg`, `ffprobe`, and `tesseract` on `PATH`, and an interpreter holding
the project's pinned dependencies); the transcript and the scene caption are turned off,
so no model is read.

Run each block from the repository root, in one shell. Name the interpreter, then make a
fresh area with an `inputs` folder for the tape and a `work` folder for every run:

```bash
PY="$PWD/.venv/bin/python"
AREA="$(mktemp -d "${TMPDIR:-/tmp}/camsplit-dock.XXXXXX")"
mkdir -p "$AREA/inputs" "$AREA/work"
"$PY" camsplit.py synth --out "$AREA/inputs/demo.mp4"
```

Run the job on the tape, with the work folder and two settings, as the app passes them:

```bash
"$PY" dock/dock.py run --item "$AREA/inputs/demo.mp4" \
  --work "$AREA/work" --no-transcript --no-scene
```

It prints split's progress lines and its `OK` line, runs `clean` (video and audio by
default; pass `--dock-clean off` to skip), then prints one line per clip from categorize
and its total, and ends with the job's own two lines, exiting 0:

```text
clips 4 · dated <d> · look <k>
record: demo/dock/run-01/
```

`<d>` and `<k>` add up to 4: every clip not dated needs a look. The record is
`$AREA/work/demo/dock/run-01/record.json`, one row per clip. Then open what the run made:

```bash
"$PY" dock/dock.py show --item "$AREA/inputs/demo.mp4" --work "$AREA/work"
"$PY" dock/dock.py report --item "$AREA/inputs/demo.mp4" --work "$AREA/work"
```

`show` reveals `$AREA/work/categorized/run-01/by_year` in Finder (the run folder itself
when no clip was dated) and prints `shown 1`;
`report` opens `$AREA/work/demo/run-01/report.html` and prints `opened 1`. To open the
interactive boundary review page in the default browser on a local loopback server
(press Ctrl-C or close the tab to stop it, printing `reviewed 1`):

```bash
"$PY" dock/dock.py review --item "$AREA/inputs/demo.mp4" --work "$AREA/work"
```

Run `doctor` (which takes no `--item` and checks packages, core binaries, optional models,
and the work folder when `--work` is passed):

```bash
"$PY" dock/dock.py doctor --work "$AREA/work"
```

It prints one `[OK]`/`[WARN]`/`[FAIL]` line per check, closes with
`doctor: <ok> ok · <warn> warn · <fail> fail` and a schema-1 `dock-record:` JSON line,
and exits 0 when every required check passes (or 1 when one fails). A run with no
work folder runs nothing:

```bash
"$PY" dock/dock.py run --item "$AREA/inputs/demo.mp4"
```

It prints `work folder: not set` and exits 2.

## A drop through the kit's queue

The same tape can go through the queue the Dock app drains, as a drop does, with no app
installed. Make a temporary home for the kit's state folder, and store the work folder
there as the Settings window would, in the state folder's `tool-settings.json`:

```bash
DOCK_HOME="$AREA/home"
STATE="$DOCK_HOME/Library/Application Support/camsplit-dock"
mkdir -p "$STATE"
chmod 700 "$STATE"
printf '{"schema": 1, "values": {"work": "%s/work-drop"}}\n' "$AREA" > "$STATE/tool-settings.json"
chmod 600 "$STATE/tool-settings.json"
mkdir -p "$AREA/work-drop"
```

Queue the inputs folder, which holds the one tape, and drain it, then read the history as
the app does. Each command is run with `HOME` pointing at the temporary home, so the
kit's state stays inside the area; the drain posts one notification when the tape ends:

```bash
HOME="$DOCK_HOME" "$PY" dock/dock.py --mode enqueue-and-drain \
  --items "$AREA/inputs"
HOME="$DOCK_HOME" "$PY" dock/dock.py --mode status --format json
```

The drain queues one job for each tape inside the folder (recursively at any depth,
skipping hidden entries, symlinks, and camsplit output folders) and exits 0. Standalone
stage actions (`analyze`, `cut`, `clean`, `categorize`, `replan`, `compare`,
`compare-audio`, `keep`) and the global `library` action (which opens the browser
**Library / Re-date** and **Compile** UI for `--work`) run through the same `dock.py`
entry point. The status
document's `history` holds one row for the tape, shaped like this:

```text
"summary": "4 clips, <d> dated, <k> need a look",
"record": "demo/dock/run-01/record.json",
"record_base": "<the area's real path>/work-drop",
```

A stored setting that fails its check refuses the job before anything runs: store
`"crf": 99` beside the work folder and drain again, and the row reads
`refused: setting "Quality": must be at most 51`.
