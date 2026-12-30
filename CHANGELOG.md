# Changelog

Notable changes to this project, newest first.

## 0.6.1 - 2026-12-29

### Fixed

- `clean` now prepends `aresample=async=1:first_pts=0` to its audio filter chain
  (`aresample=async=1:first_pts=0,highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled`)
  so VHS digitizer audio PTS gaps are padded with silence instead of breaking A/V sync,
  and inserts `fps=<rate>` right after `bwdif` when deinterlacing so a dropped-frame VFR
  tail cannot stretch the last frame's duration.
- `clean.json` now records the configured `audio_bitrate` instead of a hardcoded `192k`.
- `recategorize` now preserves `reset_years` and `short_clip` thresholds when
  re-evaluating flags, validates `--out-dir` containment and rollback, rejects `--shift`
  year deltas of `0`, and enforces strict JSON validation.
- `compile` now enforces output-area containment, refuses empty unit sets and existing
  output overwrites, re-raises `UsageError` cleanly, skips duplicate dynamic normalization
  and limiting on already-cleaned clips, and uses ` - ` in chapter titles.
- Review app, Dock server, and Windows app hardening: preflight post-cut option
  validation before cutting, bounded compile worker/pipe shutdown, numeric `run-N`
  sorting, full busy-state control locking, calendar-date validation, keep-retire
  confirmation, and transient compile-status poll retry with backoff.

## 0.6.0 - 2026-12-27

### Added

- `recategorize` command (`src/cs_recategorize.py`, `src/cs_recategorize_plan.py`,
  `src/cs_recategorize_cli.py`): re-dates and reorganizes clips in an existing
  `categorized/run-NN` folder via `--overrides` and `--shift` (with `--dry-run` and
  `--out-dir`) without re-running Whisper, Ollama, Tesseract, or `clean`, preserving
  sidecar `Title text:`, `Scene:`, and `Transcript:` lines and backing up
  `categorize.json` atomically.
- `compile` command (`src/cs_compile.py`, `src/cs_compile_load.py`,
  `src/cs_compile_cards.py`, `src/cs_compile_media.py`, `src/cs_compile_cli.py`): merges
  dated clips from a categorized folder into chronological day, month, and/or year MP4
  compilations (`--group`, `--year`, `--month`, `--day`) with 2-second date title cards or
  3-second corner overlays (`--overlay`) and embedded MP4 chapter markers.
- **Library / Re-date** tab in the Review UI and `library` global action in the Dock app
  (`load-library`, `preview-recategorize`, `apply-recategorize`, and `compile-library`
  backend actions) to preview/apply date overrides and build compilations from the
  browser.
- Hand-run walkthroughs for `recategorize` (`samples/recategorize.md`) and `compile`
  (`samples/compile.md`).

### Changed

- `split` now runs `clean` by default (video + audio, 12-line head-switching band) into
  `clean/` beside `clips/`; pass `--no-clean` to skip.
- `clean` now filters audio by default (`highpass=f=80,adeclip=w=15:o=50,afftdn=nr=12,dynaudnorm`
  into AAC at 192 kbps; pass `--no-audio` to copy audio unchanged) and masks 12
  head-switching band lines by default (`--band-lines 12`).

### Fixed

- Static-picture and date-jump boundary detection fixes, plus hardening across `compile`
  (symlink and path containment checks, stream-compatibility checks, constant-memory PNG
  date-card piping, and bounded process-tree memory limits), `recategorize`, `categorize
  --resume`, core media and Ollama helpers, the Review loopback server, and the Dock app.

## 0.5.1 - 2026-12-26

### Fixed

- Synced `camsplit.__version__` and `csa_stages.TOOL_VERSION` to `0.5.1`.
- Restored CLI flag hints (`--whisper-model`, `--vad-model`, `--ollama-models`,
  `--caption-model`, `--min-clip 0`, and `categorize --help`) alongside Dock Settings hints
  in missing-model and dropped-span messages.
- Threaded `keep_retire` (inverted from Dock's "Keep work area active after Keep" setting)
  into loopback Review sessions and failed closed (`403`) on `keep-outputs` when no keep
  destination is configured.
- Updated `app/app.md`, `app/cs_app/cs_app.md`, and `app/samples/check-manifest.txt` to
  document all ten Review actions, fixed `dock/dock.py review` usage in `README.md`, and
  stripped the four new `native-input` markers during public export.

## 0.5.0 - 2026-12-26

### Added

- Interactive **Review boundaries** loopback web app launched directly from the Dock app
  (`dock/dock.py review`), supporting plan editing, re-cutting, cleaning, categorizing,
  replanning, video/audio comparison, preflight doctor checks, and model setup.
- **Camsplit Review** app (`app/`, built on `page_app_kit` and `menubar_kit`): opens an
  analyzed run folder to inspect thumbnails, toggle, delete, or promote boundaries, save
  `plan.json` and `report.html`, run `cut`, `clean`, `categorize`, `replan`, `compare`,
  and `keep`, and run **Doctor** and **Setup models**.
- Standalone Dock stage actions (`dock/src/cd_stages.py`, `dock/camsplit.dock.json`): adds
  `analyze`, `cut`, `clean`, `categorize`, `replan`, `compare`, `compare-audio`, and `keep`
  actions, global-action records, macOS standard install-folder fallback (`ffmpeg`,
  `ffprobe`, `tesseract`, and `ollama`), and Settings parity (`--dock-clean`, deinterlace,
  band lines, chroma shift, denoise, `Resume scope`, `Keep destination folder`, and
  `Keep work area active after Keep`).
- `reclock` command (`src/cs_reclock.py`, `src/cs_reclock_cli.py`): re-runs only stamp
  location and clock reading on `--input` against an existing `signals.json`, preserving
  saved junk, cuts, frame scores, duration, and audio-step signals while writing a new
  `signals.json` (with `reclocked_from`) and `plan.json` into the next free `run-NN`
  folder.
- `categorize --resume` (`src/cs_categorize_resume.py`): writes per-clip `progress.jsonl`
  checkpoints and carries over already-passed clips with intact `.mp4` and `.txt` outputs
  from matching prior runs without re-running OCR, scene captions, or transcription.
- `categorize --use-latest-signals`, `categorize --date-overrides FILE`
  (`src/cs_categorize_overrides.py`), `--clean-names`, and `--separate-notes`.
- Public README screenshots for the Dock app, Review UI, and HTML report.

### Changed

- Hardened review-server origin/CSRF/path checks, `kqueue` Ollama exit watching, ExFAT
  sidecar filtering, and cross-platform test isolation.

## 0.4.0 - 2026-12-23

### Added

- The Dock app, **Camsplit**, installed on macOS with
  `python dock/dock.py --mode install-app`: dropping tapes, or folders of tapes, on its
  icon or its window queues each tape, at any depth in a folder, splits it into clips,
  optionally cleans them (`off`, `video`, or `video+audio`), and sorts the clips by their
  date stamp, one tape at a time. Its window shows the queue, the running tape's
  progress, and the history, offers Show clips and Open report on a finished run, and sets
  every option of `split` and `categorize` in its Settings window. `dock/dock.md` covers
  it. It runs on the dock kit, vendored at `dock_kit/` with the libraries it imports and
  builds, signs, and installs the app through: `help_formatter`, `atomic_write`, `run_lock`,
  `signed_app`, `launchd_agent`, `os_schedule_gen`, `inkscape_locate`, `swift_gate`,
  `pyproject_config`, `venv_prune`, `nested_checkout`, and `tool_subdirs`.
  `camsplit_project/` finds them from `[tool.camsplit] shared_libraries` in
  `pyproject.toml`.
- A `Scene:` line in each clip's text record, between `Title text:` and `Transcript:`:
  one sentence from a local Ollama vision model (`qwen2.5vl:3b` by default,
  `--caption-model` for another) looking at five frames of the clip with the date stamp
  blacked out, labeled `[machine-generated, local Ollama <model>]`. camsplit starts its
  own Ollama server on the loopback address for each run, with hosted models turned
  off, and stops it after. It is made when Ollama and the model are installed;
  `--scene` requires it and `--no-scene` turns it off. The server reads the `ollama`
  folder of camsplit's models folder, or `--ollama-models`. The caption model must
  support a context of 8,192 tokens, which camsplit asks for so the five frames fit.
- `--resume` on `analyze` and `split`: skips any tape that already has a completed run
  under `--work` (matching `plan.json` name, size, and head SHA-256, `report.html`, and
  for `split`, a matching `(splits*.csv, clips*)` pair containing all planned regular
  clip files), leaving any partial run untouched.
- `--input-dir DIR` (repeatable, combinable with `--input`) and `--recursive` on
  `analyze` and `split` (`src/cs_discover.py`): discovers video files in sorted path
  order while skipping hidden entries, `.part` files, symlinked folders, symlinked files
  escaping the root, and camsplit's own output folders, assigning collision-free flat
  slugs and protecting every input tree from writes.
- `--progress-lines` on `split` and `categorize` (`src/cs_progress.py`): prints flushed
  progress lines (`tape: step <n> of 8`, `clips: clip <n> of <N>`) for progress bars
  without changing default output.
- Picture-hold boundary gates (`src/cs_hold_gate.py`, `src/cs_audio_step.py`):
  `--gap-hold-max` (default `0.4`) and `--gap-score-max` (default `26.0`) reject
  low-score held gaps, and `--cut-hold-max` (default `0.7`) with `--cut-audio-step-min`
  (default `0.06`) rejects unconfirmed held cuts in visual disturbance bursts or without
  an audio spectral step.
- **Doctor** and **Setup models** actions (`dock/dock.py doctor`,
  `dock/dock.py setup-models`, and in-app actions): `doctor` checks required Python
  packages, `ffmpeg`, `ffprobe`, `tesseract`, optional Whisper/VAD tools and models,
  optional Ollama and local caption model manifests, and the work folder when set.
  `setup-models` downloads missing pinned Whisper and VAD models over HTTPS with
  SHA-256 verification, symlink checks right before atomic replacement, and isolated
  loopback `ollama pull` with `OLLAMA_NO_CLOUD=1` (refusing cloud models).
- Flat-gray no-signal detection (`gray` junk kind, `--gray-chroma-max`, default `12.0`):
  treats neutral flat-gray digitizer screens as junk gaps rather than recording frames.
- Plausible-year filtering (`--min-year`, default `1975`; `--max-year`, default `0` for
  the current year) and same-scene held-date filtering (`--date-hold-max`, default `0.60`)
  to drop OCR misreads and date-only flickers across a continuous shot.

### Changed

- `analyze` and `split` now stage per-frame stamp crops in an ephemeral local temporary
  directory and copy only `clock.log` into `.scratch/clock/`, avoiding gigabytes of
  cluster slack on ExFAT drives. Pass `--keep-clock-scratch` to retain raw crops.
- `categorize`'s transcript is now made only when it is installed. With neither
  `--transcript` nor `--no-transcript`, a run whose `whisper-cli` or model files are
  missing goes on, and each text record says `not made (<what is missing and where it
  goes>)`, where it used to exit 2. `--transcript` requires the transcript, as the old
  default did; `--transcript` and `--no-transcript` together are a usage error.
- `categorize.json` moves to schema `2`: `settings.transcript` is `auto`, `require`, or
  `off`, where it was `true` or `false`. `settings` gains `scene`, `caption_model`, and
  `ollama_models`, and each clip a `scene` status.

### Fixed

- `categorize` skips hidden files (such as macOS ExFAT `._*.mp4` AppleDouble metadata
  files) when scanning a clips folder.
- `locate` rejects tall vertical regions (`height > width * 1.5`) so right-edge vertical
  overscan strips no longer shadow horizontal camcorder date stamps.
- Hard-cut detection clamps backward decoded timestamps monotonically so tapes with
  corrupt H.264 frame-reorder timestamps still write a monotonic `signals.json` that
  `replan` can load.
- Process-tree memory bounds (`cs_proc.run_bounded`) now also cover `locate`, `cut`,
  `report` thumbnails, and `probe`, completing bounded execution across every
  untrusted-media `ffmpeg`, `ffprobe`, `tesseract`, and `whisper-cli` call.
- Hardening across CLI, Dock, and Review paths: rejects non-finite or negative probed
  durations and fails closed on `NaN` duration checks; enforces regular-file and swap
  checks in `keep` and bounded regular-file reads in `signals`, `truth`, `categorize`,
  `scratch`, and the loopback review server; caps duration-scaled subprocess timeouts at
  four hours; handles `RecursionError` in `recipe` JSON parsing; strips folder paths on
  POSIX `bytes` errors in `clean`; verifies SHA-256 and re-checks symlinks before
  replacing files in `setup-models`; and hides unsupported buttons while displaying
  thumbnail-remap warnings in loopback browser review mode.

## 0.3.0 - 2026-12-07

### Added

- `clean --audio`: filters every audio stream of a clip through the audio cleanup chain
  (`highpass=f=80,adeclip=w=15:o=50,afftdn=nr=12,dynaudnorm`) into AAC at 192 kbps instead of
  copying it unchanged, and verifies every cleaned audio stream's duration stays within
  0.1 s of its source. `clean.json` moves to schema `2`, adding an `audio` object
  (`codec`, `filter`, `bitrate`) under `settings`. See `samples/clean.md` for a hand run.
- `keep`: copies chosen clips, categorized folders, or run outputs out of a `--work` area
  into `--dest`, preserving relative paths under `--work`, and writes `.scratch-done`
  atomically at `--work`'s root unless `--no-retire` is given. Refuses before writing
  anything if any target exists, if any source escapes `--work`, or if any symlink is
  encountered. `analyze` also records regenerable `.scratch` and `thumbs` folders in
  `<work>/.scratch-caches`.
- Process-tree memory bounds added for initial untrusted-media native tool calls
  (`ffmpeg`, `ffprobe`, `tesseract`, `whisper-cli`) through the vendored `bounded_run`
  library, including a new `stream_bounded` entry point for raw video and audio decoding,
  failing closed when a child's process tree exceeds its memory limit (`0.4.0` extends
  `cs_proc.run_bounded` to the remaining `locate`, `cut`, `report` thumbnail, and `probe`
  calls).

### Changed

- `camsplit --version` and every generated `tool_version` field now match the package
  version (`0.3.0`).
- `README.md` lists all ten commands (including `keep`) and drops the stale version line;
  `samples/README.md` corrects the baseline `compare` output folder name (`compare-2`).

### Fixed

- Every `ffmpeg` and `ffprobe` read of a tape or clip now passes a container demuxer
  whitelist (`FORMAT_WHITELIST`) through one helper, and `compare --audio` forces the
  `wav` demuxer when reading its rendered WAV files, preventing disguised `ffconcat` or
  image-sequence inputs from reading unintended files.
- Hard-cut detection (`analyze` and `split`) now passes the same demuxer whitelist to
  OpenCV's FFmpeg backend, pre-opens the tape through FFmpeg alone before PySceneDetect's
  `CAP_ANY` open, and rejects any capture opened by a non-FFmpeg backend.
- `clean` caps per-clip `ffmpeg` timeouts at four hours so a container claiming a huge
  duration cannot buy an unbounded run.
- Failure reasons in `categorize` clip placement and `OSError` or scratch reads strip
  machine folder paths before printing or recording.
- Reliability and portability fixes in `bounded_run` and `camsplit`, including rejecting
  non-finite or non-positive timeouts before spawning, bounded memory watchdog walks,
  clean stream shutdown on interrupts, and Linux and Windows path and test fixes.

## 0.2.0 - 2026-11-17

### Added

- `categorize`, the stage after `cut`: `categorize --clips-dir <folder>`
  (repeated per tape) votes one camera date per clip from the stamp readings inside the
  clip's span of the tape, copies the clip into a new `work/categorized/run-NN` folder,
  under `by_year/` when the date is trusted or `undated/` when a flag is raised
  (`no-stamp`, `low-confidence`, `implausible`, `reset-clock`, `out-of-order`), and writes
  a text record beside each copy: the stamp's reading, any title overlay read from the
  clip's frames with `ffmpeg` and `tesseract`, and a local Whisper transcript from
  `whisper-cli`. It never overwrites, fingerprints every input before and after, records
  the run in `categorize.json`, prints one line per clip as it finishes, and exits 1 when
  a clip failed or an input changed. Its options are `--plan`, `--splits`, `--work`,
  `--min-confidence` (default 0.8), `--link`, `--no-transcript`, `--whisper-model`,
  `--vad-model`, and `--language` (default `en`). The transcript needs `whisper.cpp` and
  two model files that camsplit never downloads; `--no-transcript` needs neither, and
  `--help` prints the models folder's default path whole, spaces included. See
  *categorize* in `camsplit.md`, and `samples/README.md` for a hand run on the demo tape.
- `compare`, for choosing VHS cleanup filters by eye: it renders a `--seconds` excerpt
  (default 10, at most 120) from `--start` of one clip beside itself after each candidate
  filter, from `--variants` JSON or a built-in list of sixteen, times each filter against
  real time, and writes a side-by-side video, `--stills` stills (default 3),
  `compare.html`, and `compare.json` into a new `work/<slug>/compare` folder. The
  excerpt's `idet` interlacing verdict heads the page. A filter must be one linear chain
  of filters on an allowlist that takes no file path; a variant that fails, or changes
  the picture's size or frame count, is recorded `FAIL` and the run exits 1. A full disk
  or refused permission while one variant renders fails that variant only, and
  `compare.json` is still written.
- `compare --baseline`, one filter chain held to the variants' checks that the left side,
  the unfiltered stills, and every variant start from, so each page compares one step
  against the step before it. `compare.json` gains a `baseline` block.
- `compare --audio`, for choosing the audio cleanup by ear: it compares the clip's first
  audio stream instead of its picture, rendering the excerpt's sound unfiltered (after
  `--baseline`, if any) and after each audio variant to a 16-bit PCM WAV at the clip's
  own rate and channels, timing each against real time, and measuring its mean and peak
  level with `volumedetect`. `--variants` and `--baseline` then hold audio chains, held
  to a second allowlist that takes no file path (`loudnorm` only without its
  `stats_file`; `arnndn` and filters that change the sound's length refused); a picture
  filter under `--audio`, or the reverse, exits 2, and `--stills` is ignored. The
  built-in audio list has nine variants: a highpass, a 60 Hz hum notch, three `afftdn`
  strengths, `adeclick`, `adeclip`, `loudnorm`, and `dynaudnorm`; `anlmdn` is left out,
  since `ffmpeg` 9.0.2 faults in it. It writes `compare.html`, with an original and a
  filtered player per variant and each file's levels, `compare.json`, and `audio/` into
  the next free `compare` folder. A clip with no audio stream, an excerpt holding none, a
  run whose WAVs would pass 2 GiB, and a clip whose audio timestamps claim less sound
  than it decodes to each exit 2 and leave no empty compare folder. Every WAV is also
  capped as it is written, and a variant that reaches its cap, or ends more than 0.1 s
  from the original's length, fails; a full disk or refused permission while one variant
  renders fails that variant only. `compare.json` names its run's kind in a `mode` key,
  `picture` or `audio`, in both kinds of run. See *Comparing the sound* in
  `camsplit.md`, and `samples/README.md` for a hand run that ages the demo tape's sound.
- `clean`, the VHS cleanup stage: `clean --clips-dir <folder>` re-encodes
  every `.mp4` clip of a clips folder through one chain: `bwdif` deinterlacing when
  `idet` reads the clip interlaced (`--deinterlace {auto,on,off}`), the head-switching
  band masked black (`--band-lines`, default 8), the chroma shifted left
  (`--chroma-shift`, default 4), and a light `hqdn3d` (`--denoise {light,none}`). Video
  is encoded as `cut` encodes it (`--crf 18`, `--preset medium`) and audio is copied.
  The cleaned clips keep their names in a new `clean` folder beside the clips folder,
  each checked against its source's size, sound, and length before it is published, and
  `clean.json` records the settings and each clip's reading and status. A clip that fails
  is recorded with a one-line reason and the rest run; it exits 1 when any clip failed.

  A failure reason in `compare` or `clean` names files only: the clips, output, and
  parent folders are cut out of any `ffmpeg` or `ffprobe` text before a reason is
  recorded or printed, and printed names and reasons escape control characters, line
  separators, and lone surrogates. `categorize` holds its printed lines and text records
  to the same escaping, and a failed title or transcript read records neither a program's
  path nor a home-folder path. As `clean` does, `categorize` reads every clip as MP4, and
  `compare` every `.mp4`-named input, whatever the file holds, so a `.mp4` that is really
  an `ffconcat` script cannot pull in files the run was not given.

### Changed

- The README lists all nine commands, with the prerequisites of `categorize`, `compare`,
  and `clean`, and every command in `samples/` runs from the clone's root.
- Tests only: the frame scorer's bookkeeping is now measured by tests rather than
  excluded from coverage, with byte-identical scores on the demo tape, and the property
  tests load one deterministic Hypothesis profile.
