# dock_kit samples

A stand-in tool and its entry script, for running the kit by hand without a real tool and
without touching your own home folder.

| File | What it is |
| --- | --- |
| `manifest.json` | The sample tool's manifest: a `run` action with progress and a record, an `undo` action with a confirmation, and the `app`, `record` and `tracks` sections. Its override shows a subfolder's row as outcome `subfolder` in the `look` tone, in place of `skipped`; its reason gives that row the line `skipped: a folder, not a file`, filled from the record's `after` object; its note adds `subfolders are counted, never read` under it; and its cover makes the window try `cover.jpg`, then `folder.jpg`, in the dropped folder, with no embedded picture. |
| `icon/app-icon.svg`, `icon/app-icon-small.svg` | The two drawings the `app` section names: the full-detail icon, and the one for 32 pixels and smaller. |
| `example_tool.py` | The stand-in tool: prints `written <files> · skipped <folders> · errors 0` for `--path`; with `--progress`, a `step N of M` line per entry and a small run record first; with `--undo`, removes the newest record (`example_tool.md`). |
| `example_entry.py` | The entry script a tool ships: it puts the kit on `sys.path` and calls `dock_kit.main`. |
| `stdout.txt`, `summary.txt` | One run's stdout and the summary it renders to. |

## Run it by hand

Use Python 3.12 or later (macOS's own `python3` is older), and point `HOME` at a fresh
temporary folder, so the kit's state folder and any Quick Action land there and not in
your real home. From the kit's folder:

```bash
HOME="$(mktemp -d "${TMPDIR:-/tmp}/dock_kit_sample.XXXXXX")"
export HOME
mkdir -p "$HOME/Sample Album/Extras"
touch "$HOME/Sample Album/one.txt" "$HOME/Sample Album/two.txt" "$HOME/notes.txt"
python3.12 samples/example_entry.py --mode enqueue \
  --items "$HOME/Sample Album" "$HOME/notes.txt"
python3.12 samples/example_entry.py --mode drain
python3.12 samples/example_entry.py --mode status
cat "$HOME/Library/Application Support/example-tool-dock/history.jsonl"
```

`enqueue` posts one notification, `notes.txt`, prints the two lines below, and exits 1,
because `notes.txt` was refused:

```text
refused <HOME>/notes.txt: this tool takes folders, not files
queued 1 item, refused 1
```

`drain` runs the album, posts one notification, `Sample Album`, and prints:

```text
Sample Album: 2 written, 1 needs a look
ran 1 item
```

The run wrote its record into the album, `.example/run-<n>/record.json`. `status` shows
`pending: 0`, `drainer: not running` and one history row. The history holds one line (the
job id, times and run number vary):

```json
{"job_id": "<20 digits>-<8 hex>", "item": "<HOME>/Sample Album", "exit_code": 0, "summary": "2 written, 1 needs a look", "started": "<ISO UTC>", "ended": "<ISO UTC>", "action": "run", "values": {"written": "2", "skipped": "1", "errors": "0", "look": "1"}, "record": ".example/run-<n>/record.json"}
```

### The status document, remove and stop

Queue the album again, for the `undo` action this time, and read the status document the
Dock app reads:

```bash
python3.12 samples/example_entry.py --mode enqueue --action undo \
  --items "$HOME/Sample Album"
python3.12 samples/example_entry.py --mode status --format json
```

It prints one line of JSON (shown here wrapped, with the paths and ids cut): `waiting`
holds the undo job, `running` is `null` because no drainer holds the queue, and
`history` holds the run above, newest first.

```json
{"format": 1, "name": "example-tool", "display_name": "Example Tool",
 "help_line": "Drop a folder on the icon to process it.",
 "state_dir": "<HOME>/Library/Application Support/example-tool-dock",
 "history_file": "<state_dir>/history.jsonl",
 "notifications_file": "<state_dir>/app-notifications.json",
 "draining": false,
 "waiting": [{"job_id": "<id>", "item": "<HOME>/Sample Album", "action": "undo"}],
 "running": null,
 "history": [{"job_id": "<id>", "item": "<HOME>/Sample Album", "action": "run", "...": "..."}],
 "skipped_history_lines": 0,
 "actions": [{"name": "run", "label": "Process", "confirm": null, "offer_when": null,
              "symbol": null, "tracks": null},
             {"name": "undo", "label": "Undo",
              "confirm": "Remove the newest run record in {item_name}?", "offer_when": null,
              "symbol": null, "tracks": null}],
 "tracks": {"schema": {"field": "schema", "equals": 1}, "list": "entries", "...": "..."},
 "cover": {"files": ["cover.jpg", "folder.jpg"], "embedded": false}}
```

Take the waiting job's id from `waiting` and try to stop it, then remove it, twice:

```bash
job="<the waiting job's id>"
python3.12 samples/example_entry.py --mode stop --job "$job"
python3.12 samples/example_entry.py --mode remove --job "$job"
python3.12 samples/example_entry.py --mode remove --job "$job"
```

The stop is refused, since the job waits rather than runs: `refused: <id> is not running`
on stderr, exit 1. The first remove prints `removed <id>` and exits 0; the second prints
`<id> is not waiting` on stderr and exits 1. Stopping a job that runs needs one that runs
long enough to catch; the kit's live test does it (`tests/test_dk_stop_live.py`).

`--mode install-quick-action` with the same temporary `HOME` writes
`$HOME/Library/Services/Process with example-tool.workflow`, and
`--mode uninstall-quick-action` removes it. Finder does not offer an action from a
temporary home; install under your real home only for a real tool.

`--mode install-app` is not part of this walk-through: it builds and signs a real app and
installs it into `~/Applications`, so it refuses a linked worktree and needs Xcode,
Inkscape and a codesign identity. The kit's suites install the sample's app on a
scripted host instead (`tests/test_dk_app_install.py`); `dock_kit_app.md` describes the
steps.
