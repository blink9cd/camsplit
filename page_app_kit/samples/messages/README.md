# Message fixtures: page to Swift

Each `.json` file is one message the page posts through
`window.webkit.messageHandlers.pageApp.postMessage`, in the shape
`{"id", "action", "request"}`. Every path in them is a placeholder such as
`/path/My Crossword`, never a real machine path.

| File | Purpose |
| --- | --- |
| `fill.json` | A backend (manifest) action, `fill`, with a project folder request |
| `choose-folder.json` | Native action: folder panel, replies `{"path": str or null}` |
| `choose-file.json` | Native action: file panel limited to `json` and `txt` |
| `save-file.json` | Native action: save panel for `source`, with `suggested_name` |
| `reveal.json` | Native action: show `path` in Finder |
| `open-recent.json` | Native action: reopen a recent project at `path` |
| `confirm.json` | Native action: a warning sheet with `title`, `message` and the `confirm` button's label; replies `{"confirmed": bool}` |
| `confirm-too-long.json` | Invalid: a `confirm` whose `title` is 121 characters, one over the limit of 120; expected error kind `native`, and no sheet |
| `cancel.json` | Native action: stop the running command; always accepted, empty request |
| `bad-id.json` | Invalid: the `id` violates `^[A-Za-z0-9-]{1,64}$`, expected error kind `bad-message` |
| `oversize-note.md` | Explains why the 4 MiB oversize case is generated in tests |

The `cancel` request body is empty because the contract names no field for it; one command runs
at a time, so there is nothing to select.
