# dock

Run camsplit on tapes from the Dock. `dock/dock.py` installs a Dock app named
**Camsplit**: dropping tapes on its icon or its window, or picking them with the
window's `Choose Tapes…` button, queues each tape, and the app
splits each one into one clip per recording and then sorts those clips by the date
stamped on them, one tape at a time. The window shows the queue, the running tape's
progress, and the history, with each finished tape's clips listed under its row, and
offers Show clips, Open report, and Review boundaries on a finished run. Every option of `split` and
`categorize` is set in the app's Settings window, alongside an optional Clean clips step, so everyday use needs no command line.

Everything but the manifest, the icons, and the job commands is the dock kit's: the
queue, the runs, the run history, the notifications, the Settings window, the app, and
every `--mode` below. `dock.py` locates the kit, names the manifest beside it,
`camsplit.dock.json`, and hands the job commands (`run`, `show`, `report`, `review`,
`analyze`, `cut`, `clean`, `categorize`, `replan`, `compare`, `compare-audio`, `keep`,
`doctor`, `setup-models`, and `library`) to `src/cd_cli.py` (`src/cd_cli.md`). The kit's own docs, `dock_kit.md`,
`dock_kit_manifest.md` and `dock_kit_app.md` in the kit's folder, cover the queue, the
history, the Settings window and the app in full.

## What a drop runs

For each tape, the app runs this folder's `dock.py`, by its absolute path, whatever
folder it was started from, with the settings the Settings window holds appended as
whole argv parts:

```text
python <this folder>/dock.py run --item <the tape> [settings argv...]
```

`python` is the interpreter that installed the app, so install with the interpreter that
holds the project's dependencies (`camsplit.md`, "Prerequisites"). The job runs
`camsplit.py split --no-clean` on the tape into the work folder, then `camsplit.py clean`
(video and audio by default, or video-only when **Clean clips** is `video`, skipped when
set to `off`), then `camsplit.py categorize` on the clips that run made, and writes a dock
record of the tape's clips;
`src/cd_cli.md` covers each step, the two lines it ends with, and its exit codes. A run
past the `run` command's `timeout_seconds` in `camsplit.dock.json`, set to cover a long
tape's analyze, cut, and captions, is stopped and recorded as timed out.

A dropped file is a tape when its name ends, in any case, with one of the video
extensions camsplit's `split` takes. Their one source is `cs_evaluate.VIDEO_SUFFIXES` in
camsplit's `src/`: the manifest's list is a copy the kit reads, and a test holds the two
equal. A dropped folder is not a job of its own: it queues one job for each tape inside it,
at any depth, sorted by path. Hidden names, linked folders, and any file that is not a tape
are left out, and so is every folder camsplit itself wrote, so a work folder inside the drop
is never split again: the manifest's `skip_folders_holding` is a copy of
`cs_discover.OWN_OUTPUT_ARTIFACTS`, which `--input-dir` follows, and a test holds the two
equal. A drop of more than 50 tapes from folders asks first. A drop never runs another
camsplit command.

## The work folder

Every run goes into one work folder, the **Work folder** setting: split writes each
tape's run folder there (`<work>/<slug>/run-NN/`), categorize its sorted copies
(`<work>/categorized/run-NN/`), and the job the tape's record
(`<work>/<slug>/dock/run-NN/record.json`). It is required: until it names a folder that
exists, every job is refused before it starts, with
`refused: setting "Work folder": is required` when it is blank. A tape dropped from anywhere then writes nowhere
near its own folder, and the window reads each record under this folder, never under
the tape, which is why the kit needs the setting to be set rather than left to a
default. A record the window reads must resolve inside the folder, links included.
Until it is set, the app's window says `Work folder is required. Set it in Settings before
dropping.` above its drop area, and a tape dropped on the window or the Dock icon opens
the Settings window rather than queuing.

## Settings

The Settings window groups the settings as below; Clean, Models, and Cut detection open
collapsed. A setting left blank passes nothing, so camsplit's own default applies, which
the field shows in gray. A value is checked before each job (a number in its bounds, a
text value against its pattern, a folder that exists), and one that fails refuses that
job, naming the setting, as in `refused: setting "Quality": must be at most <max>`. A value
camsplit's own parser refuses fails the job with camsplit's message instead.

| Group | Setting | Passes | Blank means |
| --- | --- | --- | --- |
| Output | Work folder | `--work <folder>` | required |
| Output | Link instead of copy | `--link` when on | copies |
| Output | Resume (skip completed work) | `--resume` when on | off |
| Output | Resume scope (`both`, `split`, `categorize`) | nothing, `--dock-resume-scope split`, `--dock-resume-scope categorize` | `both` |
| Output | Keep raw clock crops | `--keep-clock-scratch` when on | off |
| Output | Keep destination folder | `--dock-keep-dest <folder>` | none |
| Output | Keep work area active after Keep | `--dock-no-retire` when on | retires |
| Clean | Clean clips (`video+audio`, `video`, `off`) | nothing, `--dock-clean video`, `--dock-clean off` | `video+audio` |
| Clean | Deinterlace (`auto`, `on`, `off`) | `--dock-deinterlace <mode>` | `auto` |
| Clean | Head-switching band lines | `--dock-band-lines <N>` (0 to 64) | `12` |
| Clean | Chroma shift pixels | `--dock-chroma-shift <N>` (0 to 16) | `4` |
| Clean | Denoise (`light`, `none`) | `--dock-denoise <mode>` | `light` |
| Transcript and caption | Transcript (`auto`, `on`, `off`) | nothing, `--transcript`, `--no-transcript` | camsplit's default, shown in gray |
| Transcript and caption | Language | `--language <code>`: `auto` or two or three lowercase letters | camsplit's default, shown in gray |
| Transcript and caption | Scene caption (`auto`, `on`, `off`) | nothing, `--scene`, `--no-scene` | camsplit's default, shown in gray |
| Transcript and caption | Caption model | `--caption-model <name>` | camsplit's default, shown in gray |
| Encoding | Quality | `--crf <N>`, in the manifest's range | camsplit's default, shown in gray |
| Encoding | Speed preset | `--preset <preset>`, x264's presets | camsplit's default, shown in gray |
| Encoding | Audio bitrate | `--audio-bitrate <N>k` | camsplit's default, shown in gray |
| Sorting | Minimum date confidence | `--min-confidence <N>`, in the manifest's range | camsplit's default, shown in gray |
| Models | Whisper model | `--whisper-model <full path>` | camsplit's default, shown in gray |
| Models | Voice-activity model | `--vad-model <full path>` | camsplit's default, shown in gray |
| Models | Ollama models folder | `--ollama-models <folder>` | camsplit's default, shown in gray |
| Cut detection | Detector (`pairs`, `scenedetect`) | `--cut-detector <detector>` | camsplit's default, shown in gray |
| Cut detection | One per other `split` tuning option | `--<option> <number>` | camsplit's default, shown in gray |

Each Cut detection tuning setting is labeled with its option's words in sentence case,
acronyms and units capitalized: `--min-gap` is **Min gap**, `--hiss-rms-db-min` is
**Hiss RMS dB min**, `--black-y-max` is **Black Y max**, and `--blue-u-min` is **Blue U
min**. `--snow-stamp-readings`, `--misread-digits`, `--min-year`, and `--max-year` take whole numbers; the rest take
any number, and camsplit's parser checks their ranges. What each option does is in
`camsplit.md` ("split" and "categorize"). A path default sits in the home folder, so
the gray text names only its file or folder.

`test_dock_parity.py` reads `split`'s and `categorize`'s own parsers and fails when an
option has no setting, when two settings name one option, when a gray default differs
from the parser's, or when a choice setting's choices differ from the parser's. The
options the job runner supplies itself (`--input`, `--input-dir`, `--recursive`,
`--clips-dir`, `--plan`, `--splits`, and `--progress-lines`) are never settings. Nor is `--work` one of its own: the runner
passes it to both commands from the Work folder setting.

## The row

While a tape runs, its row shows split's `tape: <n> of <N>` steps and then
categorize's `clips: <n> of <N>`, each with a bar. A finished tape's summary is read from
the job's counts line, `clips <n> · dated <d> · look <k>`:

```text
<n> clips, <d> dated, <k> need a look
```

With one clip it reads `1 clip`, and with one to look at, `1 needs a look`. The `look`
count is what the Dock icon's badge counts. A job that fails reads `failed: <reason>`, the
job's own reason, such as `failed: split: no clips` for a tape split found no recording
in.

The clip list under the row is read from the tape's record, the job's
`record: <slug>/dock/run-NN/` line naming its folder under the work folder. Each clip
shows its outcome, its date, and why it needs a look: `dated` (sorted into a year
folder) reads as done; `undated` and `failed` are marked for a look, with categorize's
flags or its failure reason under **Why**.

The manifest's summary rule leaves `sums` empty rather than `{"look": ["look"]}`, because the kit refuses
a sum named as one of the pattern's own groups. The pattern's `look` group is read
directly, so the badge and the summary count the same clips.

## Show clips, Open report, and Review boundaries

A finished row offers three buttons, on a Split tapes row and on each other's rows:

| Button | Runs | Its summary |
| --- | --- | --- |
| **Show clips** (`folder`) | `dock.py show --item <the tape>`: reveals the tape's latest categorize `by_year/` folder in Finder, or its run folder when no clip was dated. | `1 folder shown` |
| **Open report** (`doc.richtext`) | `dock.py report --item <the tape>`: opens the latest `report.html` in split's run folder. | `1 report opened` |
| **Review boundaries** (`slider.horizontal.3`) | `dock.py review --item <the tape>`: opens the interactive boundary review page in the browser on a loopback server pre-loaded with that tape's run and video path. | `1 tape reviewed` |

All three read the tape's latest dock record in the work folder; with none, each fails with
`no finished run of <tape name> in the work folder`.

## Doctor, Setup models, and Library / Re-date

`doctor`, `setup-models`, and `library` are global actions (`scope: "global"` in
`camsplit.dock.json`): none takes `--item`. `doctor` and `setup-models` set
`requires_setting: false`; `library` requires the **Work folder** setting
(`requires_setting: true`).

```text
python dock/dock.py doctor [settings argv...]
python dock/dock.py setup-models [settings argv...]
python dock/dock.py library [settings argv...]
```

- **`doctor`** checks the required Python packages (`scenedetect`, `cv2`, `numpy`,
  `platformdirs`), core binaries (`ffmpeg`, `ffprobe`, `tesseract`), optional
  `whisper-cli` and Whisper/VAD model files, optional `ollama` and local caption model
  manifests, and the work folder when `--work` is passed. It prints one
  `[OK]`/`[WARN]`/`[FAIL]` line per check, closes with
  `doctor: <ok> ok · <warn> warn · <fail> fail` and a schema-1 `dock-record:` JSON line,
  and exits `1` when any required check fails (`0` otherwise).
- **`setup-models`** downloads missing pinned Whisper (`ggml-large-v3-turbo.bin`) and
  voice-activity (`ggml-silero-v6.2.0.bin`) models over HTTPS with exact byte-size and
  SHA-256 verification, refusing symlinks right before atomic `os.replace`. When `ollama`
  is installed, it starts a private loopback `ollama serve` with `OLLAMA_NO_CLOUD=1`, pulls
  the configured local caption model (refusing cloud models), and stops the server
  afterward. It prints one status line per model, closes with
  `models: <ready> ready · <failed> failed` and a schema-1 `dock-record:` JSON line, and
  exits `1` when any model fails (`0` otherwise).
- **`library`** (**Library / Re-date**) opens the browser Review UI directly on the
  **Library / Re-date** tab via the local loopback server, pre-loaded with the configured
  work folder's categorized runs so you can preview/apply `recategorize` overrides and
  build `compile` day/month/year compilations without selecting a single tape. It prints
  `reviewed 1` when closed.

## Stop

Stop sends the job `SIGINT`, as a Ctrl-C, to its whole process group, so camsplit gets
it directly, and categorize stops its own Ollama server. The job waits for the running
step to wind down, says `stopped`, and exits `130`. The kit kills a job still running
after the `run` command's `stop.grace_seconds` in `camsplit.dock.json`.

## Finder's environment

A drop does not get your shell's environment. The app runs jobs with the `PATH` baked in
when it was installed, which is how camsplit finds `ffmpeg`, `ffprobe`, `tesseract`,
`whisper-cli`, and `ollama`: install again after changing your `PATH`. Nothing else is
carried, so a model folder named in a shell profile is not seen; set the Models
settings instead.

## Install the app

From this project's root folder, in the repository's main checkout (install refuses a
linked worktree), with the interpreter that holds the project's dependencies:

```bash
python dock/dock.py --mode install-app
```

That builds the kit's Swift app, draws its icon from the three drawings in `icon/`,
signs it with the identity the signing setting names, and installs
`~/Applications/Camsplit.app`. Open it once afterward, so macOS asks whether it may post
notifications. Install needs Xcode's command-line tools, Inkscape for the icon, and a
signing identity; the kit's `dock_kit_app.md` lists each refusal and step. Install again
after moving the project: its path is baked in. Like every dock kit app it runs only
while open, with no login agent. To remove it:

```bash
python dock/dock.py --mode uninstall-app
```

## Options

Every argv but the job commands (`run`, `show`, `report`, `review`, the standalone stage
commands `analyze`, `cut`, `clean`, `categorize`, `replan`, `compare`, `compare-audio`,
and `keep`, plus the global commands `doctor`, `setup-models`, and `library`) goes to the kit (`dock_kit/dock_kit.md` lists every kit mode and option; the table below covers everyday use):

| Option | Default | Description |
| --- | --- | --- |
| `--mode` | required | `enqueue`, `drain`, `enqueue-and-drain`, `status`, `stop`, `remove`, `forget`, `install-quick-action`, `uninstall-quick-action`, `install-app` or `uninstall-app`. |
| `--items` | none | The tapes, or folders of tapes, to queue; taken by `enqueue` and `enqueue-and-drain` only. |
| `--action` | `run` | What those two queue the tapes for: `run`, `show`, `report`, `review`, `analyze`, `cut`, `clean`, `categorize`, `replan`, `compare`, `compare-audio`, or `keep`. |
| `--yes` | off | Those two only: queue more than 50 tapes from dropped folders without asking first. |
| `--job` | none | The job `stop`, `remove` and `forget` act on. |
| `--rows` | `5` | How many history rows `--mode status` shows. |
| `--format` | `text` | `--mode status`'s output: `text`, or `json` for the app. |
| `--python` | this interpreter | `install-app` only: `=<path>` for the interpreter the app runs jobs with. |
| `--signing-config` | the kit's default | `install-app` only: the signing setting naming the identity. |

The queue, the history, and the stored settings (`tool-settings.json`) live in the
app's state folder, `camsplit-dock` under `~/Library/Application Support`.

## Exit codes

| Code | When |
| --- | --- |
| `0` | Every tape was queued and every job finished, or a job command finished. |
| `1` | A tape was refused, or its job failed. |
| `2` | The dock could not run (the kit's doc lists why), a shared library it imports is missing or shadowed, or a job command's usage was wrong. |
| `130` | A job command was stopped. |

## Tests

`test_dock.py` runs every suite in `tests/`. `test_dock_manifest.py` loads the manifest
with the kit, holds its extensions to camsplit's list, reads the summary, progress, and
record rules against what the job runner
prints on a fake camsplit, runs a dropped folder of two tapes through the kit's real
queue and drainer under a temporary home (and a stored Quality of 99 refused), and queues
a deep tree with a work folder inside it.
`test_dock_parity.py` holds the settings to camsplit's parsers, as above.
`test_dock_live.py` runs `dock.py run` on a `camsplit synth` tape with the real programs,
skipped without `ffmpeg`, `ffprobe`, and `tesseract`. Nothing there installs the app.
