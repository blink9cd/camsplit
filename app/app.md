# app: Camsplit Review interactive cut-review app

`app.py` checks, builds, signs, installs, and removes the **Camsplit Review** macOS app
powered by `page_app_kit` (`PageAppLive`). It lets you open an analyzed run folder,
visually inspect before/after thumbnails for every accepted boundary and rejected
candidate, toggle, delete, or promote boundaries without hand-editing `plan.json`, click
**Cut** to encode clips, manage categorized clips in the **Library / Re-date**
tab (preview clips, apply date overrides or year shifts, and compile day/month/year MP4
videos), and run in-app **Preflight / Doctor** and **Setup Models**.

## Usage

```bash
python app.py --mode check-manifest
python app.py --mode install-app
python app.py --mode uninstall-app
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--mode` | (required) | `check-manifest`, `install-app`, or `uninstall-app` |
| `--python` | this interpreter | `install-app`: Python interpreter baked into the app |
| `--signing-config` | `~/.config/swift_gate/signing.toml` | `install-app`: signing identity config |
| `--dry-bundle` | none | `install-app`: build and verify the bundle into this folder without installing |

## Actions

The manifest (`camsplit-review.page-app.json`) declares the actions handled by
`cs_app/cs_app.py`:

- `load-run`: loads `plan.json` and thumbnails from a run folder.
- `update-plan`: applies boundary toggles, deletions, and promotions, atomically replaces
  `plan.json` and `report.html`, and returns the refreshed review state.
- `cut-plan`: runs `camsplit` clip encoding on the reviewed plan and tape.
- `clean-clips`: runs `camsplit clean` over the run's clips with the selected video and
  audio options.
- `categorize-clips`: runs `camsplit categorize` on the run's clips to read titles,
  transcribe audio, caption scenes, and organize clips by date.
- `replan-run`: re-applies cut-decision parameters (`--min-clip`) against the run's saved
  `signals.json` to write a new `run-NN` plan.
- `compare-clip`: runs `camsplit compare` (video or audio) on a sample slice of the tape.
- `keep-outputs`: runs `camsplit keep` to move finished clips into the configured keep
  destination folder and optionally retire the work folder.
- `load-library`: loads a categorized run folder's clips, years, and flag counts for the
  **Library / Re-date** tab.
- `preview-recategorize`: previews old-to-new clip paths for staged date overrides and
  year shifts without modifying disk.
- `apply-recategorize`: applies staged overrides and year shifts in place with an atomic
  backup of `categorize.json` and returns the refreshed library summary.
- `compile-library`: compiles dated clips in the loaded categorized folder into day,
  month, and/or year MP4 videos with the chosen overlay mode, chapter markers, and
  optional year filter.
- `doctor`: runs preflight diagnostics (also wired to `App > Preflight / Doctor…`).
- `setup-models`: downloads and SHA-256 verifies missing Whisper/VAD models and pulls the
  configured local Ollama caption model.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Completed cleanly. |
| 1 | A build, sign, install, or uninstall step failed. |
| 2 | Usage error, missing kit, or refused manifest/install. |
