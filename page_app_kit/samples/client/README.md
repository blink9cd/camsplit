# Sample client: a manifest and its report

A minimal page app client, for checking `--mode check-manifest` by hand. Its one action,
`echo`, runs the interpreter's own `json.tool` on the request file, so the sample needs no
backend script of its own.

| File | Purpose |
| --- | --- |
| `sample.page-app.json` | The manifest |
| `icon/app-icon.svg`, `icon/app-icon-small.svg` | The two icon drawings |
| `web/index.html` | The web root's page |
| `check-manifest.txt` | The expected `--mode check-manifest` output |

From the kit's folder, run the check and compare it with the expected report; no output
from `diff` means they match:

```bash
python page_app_kit.py --mode check-manifest \
  --manifest samples/client/sample.page-app.json \
  --entry samples/client/sample.page-app.json \
  | diff - samples/client/check-manifest.txt
```
