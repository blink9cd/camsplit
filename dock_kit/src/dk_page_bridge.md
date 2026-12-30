# dk_page_bridge

Backend CLI bridge invoked by Windows `TrayKit.Shell --page-app` to execute `dock_kit`
actions for the generic Dock Web UI (`web/`).

## Command line

`TrayKit.Shell` runs `dk_page_bridge.py` under isolated mode (`python -I`), so the script
bootstraps `dock_kit/src` and sibling utilities from `__file__`. All options are required
named flags:

| Option | Meaning |
| --- | --- |
| `--manifest` | Required: path to the tool's `*.dock.json` manifest. |
| `--entry` | Required: path to the tool's `dock.py` entry script. |
| `--action` | Required: one of the ten declared bridge actions below. |
| `--request` | Required: path to the UTF-8 JSON request file written by `TrayKit.Shell`. |

### Actions

| Action | Behavior |
| --- | --- |
| `get-manifest-ui` | Returns manifest metadata, actions, settings specs, secrets specs, cover/media/tracks rules, and current stored settings. |
| `get-status` | Returns the live queue/history status document enriched with per-row record details, callouts, pictures, and cover previews. |
| `enqueue` | Queues `--items` (and optional `--file`) for a manifest action and spawns a detached background drainer. |
| `run-global` | Queues a `global` manifest action without items and spawns a detached background drainer. |
| `stop` | Stops a running job by `job_id`. |
| `remove` | Removes a waiting job by `job_id`. |
| `forget` | Removes finished history rows by `job_ids`. |
| `save-settings` | Validates and atomically writes `tool-settings.json`. |
| `save-toml-switches` | Updates declared boolean switches in a tool's TOML configuration file. |
| `set-notifications` | Updates `app-notifications.json` (`allowed` boolean). |

## Request safety and output contract

- Request files are opened with `O_BINARY` (avoiding Windows CRLF translation), verified as
  regular non-symlink files, and capped at `64 KiB` (`MAX_REQUEST_BYTES`).
- On success or handled error (`ManifestError`, `BadRequest`), the bridge prints one ASCII
  schema-1 JSON reply envelope (`{"schema": 1, "ok": true|false, ...}`) to stdout and exits
  `0`.
- Prerequisites: Python 3.12+, a valid dock manifest JSON file, the tool's `dock.py` entry
  script, and a JSON request file written by `TrayKit.Shell`.
