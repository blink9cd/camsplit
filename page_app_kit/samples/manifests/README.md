# Manifest fixture: menu items, a root, and extra web files

`menu-and-extra.page-app.json` is a complete manifest that also uses the three optional keys
a client adds for its own menu and for web files kept outside its web root. It is
self-contained: its icons (`icon/`) and its page (`web/`) are copies of the client sample's,
so the manifest loads with nothing outside this folder but its `root`.

| Key | What the fixture sets |
| --- | --- |
| `root` | `..`, the `samples/` folder, which contains this manifest |
| `menu_items` | Two items after Close: `export-svg` with the key `e`, and `hand-over` with no key |
| `web_extra` | `greeting.txt` and `data.json`, copied from `extra/` into the bundle's web folder under `vendor` |

The extra files are plain text and JSON rather than scripts, so the fixture tests the copy
and its path checks without adding a script for the linters to read. Each `web_extra` value
is written with the `./` prefix the manifest's other paths use; both forms name the same file.
