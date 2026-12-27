# cd_cli: the Dock app's job commands

The commands the camsplit Dock app runs for each tape and globally, through `dock.py`
beside `src/`. `run` splits a tape, cleans its clips by default (`video+audio`, `video`,
or `off`), and sorts them by date; `show`, `report`, and `review` open what the tape's
last finished run made; standalone stage actions (`analyze`, `cut`, `clean`, `categorize`,
`replan`, `compare`, `compare-audio`, and `keep`) run one stage on a single tape; `doctor`
runs preflight diagnostics; `setup-models` downloads and verifies local models; and
`library` opens the browser **Library / Re-date** and **Compile** view for the work
folder. Each takes the settings argv the app's Settings window holds, passed through
whole.

```text
python dock.py run --item <tape> [settings argv...]
python dock.py show --item <tape> [settings argv...]
python dock.py report --item <tape> [settings argv...]
python dock.py review --item <tape> [settings argv...]
python dock.py <stage> --item <tape> [settings argv...]
python dock.py doctor [settings argv...]
python dock.py setup-models [settings argv...]
python dock.py library [settings argv...]
```

## Arguments

| Argument | Required | Meaning |
| --- | --- | --- |
| `--item` | yes (per-tape commands) | The tape the command is for (`run`, `show`, `report`, `review`, and standalone stage commands `analyze`, `cut`, `clean`, `categorize`, `replan`, `compare`, `compare-audio`, `keep`; omitted for `doctor`, `setup-models`, and `library`). |

The subcommand and `--item <tape>` (or `--item=<tape>`) come first. Every part after
them is the settings argv, which the command line never reads as its own options: a
value such as `-hi` or `--item=x` reaches camsplit whole. `--work <folder>` names the
work folder, which camsplit writes every run into; each other part is a `split` or a
`categorize` option and is passed to the command that takes it, its value taken whole
even when it starts with `-` and joined to it as one `--option=value` part, so
camsplit's parser reads it as the value too. The options come from camsplit's own
parser, so a new camsplit option is routed with no change here. The runner supplies `--input`, `--input-dir`, `--recursive`, `--work`, `--clips-dir`,
`--plan`, `--splits`, and the progress-lines flag itself, so none of them is a setting. An
option neither command takes, or one missing its value, is a usage error. `show`, `report`,
and `review` read only the work folder.

## What `run` does

1. Checks the work folder exists, is a folder, and is writable; otherwise it says
   `work folder: <why>` and runs nothing.
2. Runs camsplit's split (`--no-clean`, since the dock manages clean itself) on the tape
   into the work folder, one progress line per step, with the split settings, relaying
   every line as it arrives. When split fails, the job fails with split's own reason, and
   clean and categorize do not run.
3. Unless `--dock-clean off` is set, runs camsplit's `clean` (with `--audio` for the
   default `video+audio` mode, or `--no-audio` for `video`) on the clips folder split
   named and hands the cleaned clips folder to categorize.
4. Runs camsplit's categorize on the clips folder (cleaned unless `--dock-clean off`, else
   split's), with the plan and the
   splits file beside it (the splits file whose rows name that clips folder, so a
   re-cut run folder never pairs the wrong two), relaying its lines the same way. Some
   clips failing is a finished run whose clips need a look; categorize failing as a
   whole fails the job.
5. Writes the tape's dock record, `<work>/<slug>/dock/run-NN/record.json`, with one row
   per clip (dated, undated, or failed), and prints:

   ```text
   clips <n> · dated <d> · look <k>
   record: <slug>/dock/run-NN/
   ```

   A clip needs a look when it is not dated: it failed, carries a flag (no stamp, low
   confidence, and the rest), or was copied outside `by_year/`.

The app's Stop sends SIGINT to the whole process group, so camsplit gets it directly;
`run` waits `cd_job.STOP_WAIT_SECONDS` for the running step to wind down (categorize stops its own
Ollama server), kills it if it has not, says `stopped`, and exits 130.

## What `show`, `report`, and `review` open

All three read the tape's latest dock record, passing over any record of another tape whose
name slugs to the same folder (`a.avi` beside `a.mp4`). `show` reveals categorize's
`by_year/` folder in Finder, or the categorize run folder when no clip was dated, and
prints `shown 1`. `report` opens the `report.html` in split's run folder, since
categorize writes no report, and prints `opened 1`. `review` starts a local loopback
review server (`cd_review_server.py`) pre-loaded with the run folder and video path,
opens the interactive boundary review page in the default browser, and prints `reviewed 1`
when closed.
With no record, or a recorded folder that resolves outside the work folder, each says
`no finished run of <tape name> in the work folder`.

## What `doctor`, `setup-models`, and `library` do

`doctor` checks required Python packages, `ffmpeg`, `ffprobe`, `tesseract`, optional
`whisper-cli` and Whisper/VAD model files, optional `ollama` and the local caption model,
and the work folder when set. It prints one status line per check and closes with
`doctor: <ok> ok · <warn> warn · <fail> fail`, exiting 1 when any required check fails.

`setup-models` downloads missing Whisper and voice-activity models over HTTPS with
SHA-256 verification and atomic replacement, and pulls the configured local Ollama
caption model when Ollama is installed (refusing cloud models). It closes with
`models: <ready> ready · <failed> failed`, exiting 1 when any model fails.

`library` starts the local loopback review server (`cd_review_server.py`) scoped to the
configured `--work` folder and opens the browser directly to the **Library / Re-date**
tab, forwarding the four library backend actions (`load-library`, `preview-recategorize`,
`apply-recategorize`, and `compile-library`) so categorized runs can be re-dated and
compiled without picking a single tape. It prints `reviewed 1` when closed.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done: the run finished (clips may still need a look), the folder/report/review opened, or `doctor`/`setup-models` succeeded. |
| 1 | Split, clean, or categorize failed as a whole, the record could not be written, nothing was opened, `open` failed, or `doctor`/`setup-models` reported failures. |
| 2 | A usage problem: no `--item`, an unknown setting, or the work folder unset or unusable. |
| 130 | Stopped. |
