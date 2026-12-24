# app: Camsplit Review interactive cut-review app

`app.py` checks, builds, signs, installs, and removes the **Camsplit Review** macOS app
powered by `page_app_kit` (`PageAppLive`). It lets you open an analyzed run folder,
visually inspect before/after thumbnails for every accepted boundary and rejected
candidate, toggle, delete, or promote boundaries without hand-editing `plan.json`, click
**Cut** to encode clips, and run in-app **Preflight / Doctor** and **Setup Models**.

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

The manifest (`camsplit-review.page-app.json`) declares five actions handled by
`cs_app/cs_app.py`:

- `load-run`: loads `plan.json` and thumbnails from a run folder.
- `update-plan`: applies boundary toggles, deletions, and promotions, atomically replaces
  `plan.json` and `report.html`, and returns the refreshed review state.
- `cut-plan`: runs `camsplit` clip encoding on the reviewed plan and tape.
- `doctor`: runs preflight diagnostics (also wired to `App > Preflight / Doctor…`).
- `setup-models`: downloads and SHA-256 verifies missing Whisper/VAD models and pulls the
  configured local Ollama caption model.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Completed cleanly. |
| 1 | A build, sign, install, or uninstall step failed. |
| 2 | Usage error, missing kit, or refused manifest/install. |
