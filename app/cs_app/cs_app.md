# cs_app: Camsplit Review backend

`cs_app.py` executes one declared action from `camsplit-review.page-app.json` against a
JSON request file and prints a single JSON reply envelope
(`{schema, exit, report, warnings, result}`) to stdout.

## Usage

```bash
python cs_app.py --action doctor --request samples/doctor.request.json
```

| Option | Required | Meaning |
| --- | --- | --- |
| `--action` | yes | One of `load-run`, `update-plan`, `cut-plan`, `clean-clips`, `categorize-clips`, `replan-run`, `compare-clip`, `keep-outputs`, `doctor`, `setup-models`, `load-library`, `preview-recategorize`, `apply-recategorize`, or `compile-library`. |
| `--request` | yes | Path to a regular, non-symlinked JSON object file (at most 2 MiB). |

## Exit codes

The process exits `0` whenever it writes a JSON reply envelope; the action's own status is
in the envelope's `exit` field (`0` success, `1` execution failure, `2` invalid request).
Usage errors on the command line itself exit `2`.
