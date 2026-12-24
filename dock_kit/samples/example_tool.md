# `example_tool.py`: the dock kit sample's stand-in tool

A stand-in for a real tool, so the kit can be run by hand without one. It counts what is
directly inside a folder and prints one line in the shape the sample manifest's summary
pattern reads: `written <files> · skipped <folders> · errors 0`, counting visible entries
only, and exits 0. `README.md` beside it runs it through the kit, and
`test_example_tool.py` checks it.

With `--progress` (what the sample's `run` action passes) it first writes a small run
record, `.example/run-<n>/record.json` inside the folder, with every entry unreached, and
prints `record: .example/run-<n>/`, so the kit knows the record while the run goes on.
Then, once per visible entry, it fills that entry in, rewrites the record, and prints
`step N of M`; each line is flushed at once so the kit reads it as it comes. The record
holds `schema` (`1`) and `entries`, one per visible entry: its `name`, and `after`, `null`
until the entry is reached, then `status` (`written` for a file, `skipped` for a folder)
and `kind` (`file` or `folder`). The manifest's `record` and `tracks` sections read
exactly these.

With `--undo` (the sample's `undo` action) it removes the newest `.example/run-<n>`
folder and prints `undone 1`, or `undone 0` when there is none. It never changes anything
else in the folder.

## Options

| Option | Meaning |
| --- | --- |
| `--path` | Required: the folder to count. |
| `--progress` | Write a run record and print its line first, then a step per entry. |
| `--undo` | Remove the newest run record instead of counting. |
