# tool_subdirs.py

Shared library (not a CLI) that owns the names, and the reachability rules, of the three
subdirectories a tool folder may contain. In this repository, `pyproject_config`'s test
aggregator (`test_pyproject_config.py`) imports it for the name of its grouped-suite
folder, and `swift_gate` and `pyproject_config` follow its `src/` and `tests/`
conventions.

## The three folders

| Name | Holds | Reachable from the parent via | Visibility |
| --- | --- | --- | --- |
| `tests/` | decomposed Python test suites | a `test_<folder>.py` aggregator | public |
| `lib/` | sourced shell helpers | the `<folder>.sh` primary script | private |
| `src/` | private Python modules | the `<folder>.py` primary script | private |

`tests/` is **public**: a runner reaches its contents through the aggregator. `lib/` and
`src/` are **private**: their contents serve only the tool whose folder they sit in, and
nothing outside it imports or sources them. One exception: a library's `src/` may be
reached by another tool through the library's front module (`signed_app` reaches
`swift_gate`'s signing modules this way).

Every name predicate matches the **whole** name and is case-sensitive, so
`integration_tests`, `libexec`, `src_gen`, and `Src` are left alone. Since other languages
call their own source tree `src` too, `holds_convention_content` reads the directory's
direct listing (`.py` for `tests/` and `src/`, `.sh` for `lib/`) to tell whether it is
this convention at all; an empty directory is not.

## Reach and orphans

A folder's contents run only if its parent links to them:

- `suite_orphan_reason` reports a `tests/` with no aggregator beside it, and
  `private_orphan_reason` a `lib/` with no `<folder>.sh` or a `src/` with no
  `<folder>.py`. A `lib/` beside a Python-only tool and a `src/` beside a shell-only one
  are orphans too, since Python cannot source a shell helper and shell cannot import a
  module.
- An aggregator that exists can still miss a suite. `unreached_suites` parses its source
  and returns each `test_*.py` it does not run, and `suite_reach_reason` names them in one
  line. A suite counts as reached by a call to any method named `discover`, a call to
  `fold_selected`, a star import of its module, or any import of its module in an
  aggregator that also defines a top-level `load_tests`. Unparseable source reaches
  nothing, and `unreadable_aggregator_reason` names an aggregator that cannot be read,
  together with every suite.
- `stray_reason` reports a `coverage.sh` or a `test_*.py` inside `lib/` or `src/`, which a
  folder-by-folder gate would read as a separate unit and then leave out of its parent's
  run. Asking it about `tests/` raises `ValueError`.

The check is a static read: it does not confirm that a `discover` call targets `tests/`,
and an import counts wherever it is written. The orphan checks look for the linking
parent by name, not for its `import` or `source` line.

## Public surface

| Name | Meaning |
| --- | --- |
| `SUITE_DIR_NAME` · `LIB_DIR_NAME` · `SRC_DIR_NAME` | `"tests"` · `"lib"` · `"src"` |
| `is_suite_dir(name)` · `is_lib_dir(name)` · `is_src_dir(name)` | Whole-name, case-sensitive. |
| `is_private_dir(name)` | `lib` or `src`, the set `stray_reason` governs. |
| `is_tool_subdir(name)` | Any of the three. |
| `aggregator_filename(folder)` | The `test_<folder>.py`; folds `-` to `_`. |
| `primary_script_filename(folder, dir_name)` | `<folder>.sh` for `lib`, `<folder>.py` for `src`; `ValueError` otherwise. |
| `suite_orphan_reason(folder, parent_filenames)` | One-line reason the aggregator is absent, else `None`. |
| `unreached_suites(aggregator_source, suite_filenames)` | The `test_*.py` the source does not run, sorted. |
| `unreadable_aggregator_reason(folder, error, suite_filenames)` | One-line reason naming the read failure and every suite, else `None`. |
| `suite_reach_reason(folder, aggregator_source, suite_filenames)` | One-line reason naming every unreached suite, else `None`. |
| `private_orphan_reason(dir_name, folder, parent_filenames)` | One-line reason, else `None`. |
| `holds_convention_content(dir_name, subdir_filenames)` | Is this dir the convention its name claims? `ValueError` for an undefined name. |
| `stray_reason(dir_name, subdir_filenames)` | One-line reason, else `None`; `ValueError` for `tests`. |

A tool folder may be hyphenated while a Python module name may not, so
`aggregator_filename` folds `-` to `_`; `primary_script_filename` returns the folder's own
spelling, and `private_orphan_reason` accepts either. Every reason is `None` rather than
`""` when there is nothing to report, and none holds a newline, so a caller can splice it
into one report row.

## Usage

```python
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tool_subdirs"))

import tool_subdirs  # noqa: E402 - import follows the sys.path bootstrap above

suite_dir = Path(__file__).resolve().parent / tool_subdirs.SUITE_DIR_NAME
```

## Notes

- Every function is **pure**: no file system access, no I/O, and no config. The caller
  hands in each listing and the aggregator's source.
- `[tool.mypy] mypy_path` in this repository's `pyproject.toml` names this folder, so that
  `import tool_subdirs` resolves when a single folder is type-checked alone.

## Testing tool_subdirs itself

From the repository root:

```bash
python tool_subdirs/test_tool_subdirs.py
```
