# swift_gate

Gate a SwiftPM package: a strict build, its tests, and 100% **region** coverage, at the one
macOS deployment floor the repository configures and in Swift language mode 6. In this
repository it ships for its signing-setting reader and its redaction, which signed_app
and menubar_kit use to sign an app, and to gate the Swift packages of both apps' kits.

Every `Package.swift` under `--path` is one package, gated in turn through five stages: the
manifest dump, the coverage-marker scan, the build, the tests, and the coverage measurement.
With `--sign`, a sixth signs and verifies the built executables (*Signing* below). The
pipeline is written down in one place, `src/swgate_stages.py`: `STAGES`, then the coverage
`VERDICT`, then the `FINISH` stage that takes the verdict.

## Why regions, not branches

Every other coverage gate in the repository it comes from measures branch coverage. For
Swift that number is useless: measured on Swift 6.4, the llvm-cov export SwiftPM writes
reports `branches.count == 0` for a function with three outcomes and none of them tested,
so a branch percent reads 100% over nothing. **Regions** are the unit llvm-cov actually
counts for Swift code: each `if` arm, each
`?:` arm and each statement run gets one. A probe function with three untested outcomes showed
seven regions, three of them not covered, which is the signal the bar needs.

## Requirements

- **macOS.** On any other host the gate exits 2; it never passes Swift it could not build.
- **The Swift toolchain**: Xcode or the Command Line Tools. `--swift` names a driver;
  otherwise `swift` on `PATH` is used.
- **`[tool.swift_gate] macos_floor`** in the nearest `pyproject.toml` at or above `--path`.
  A missing key is exit 2: the floor is never a silent default.
- Python 3.11 or later (stdlib `tomllib`) for the gate itself.

## Trust boundary

`swift_gate` invokes `swift package dump-package`, `swift build`, and `swift test`. SwiftPM
compiles and executes `Package.swift` manifests, build-tool plugins, and package test code
with the caller's privileges. Run `swift_gate` only on trusted packages.

## Usage

```text
python swift_gate.py --path <dir> [--exclude <path> ...] [--min-percent N] [--swift <driver>] [--scratch-path <dir>] [--timeout-seconds N] [--json] [--sign] [--signing-config <file>]
```

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--path <dir>` | yes | none | A directory holding SwiftPM packages. |
| `--exclude <path>` | no | `[]` | Prune a path from discovery and coverage; repeatable. Unioned with `[tool.swift_gate] exclude`. |
| `--min-percent <N>` | no | `100.0` | Minimum region-coverage percentage required. |
| `--swift <driver>` | no | `None` (`swift` on `PATH`) | The swift driver to run: a bare name is looked up on `PATH`, anything with a directory part must be a file. |
| `--scratch-path <dir>` | no | `None` (`swift_gate` under the system temp dir) | Base dir for build scratch, one hashed subdir per package. A given base is never chmodded: absent, it is made mode 0700; present, it must be the user's and not group- or other-writable (see below). |
| `--timeout-seconds <N>` | no | `1200.0` | Per-call timeout in seconds; a timeout fails the gate rather than hanging it. |
| `--json` | no | `False` (off) | Emit the result as JSON instead of the text report. |
| `--sign` | no | `False` (off) | After a passing verdict, sign and verify a copy of each executable product (*Signing*). Off: the setting is never read. |
| `--signing-config <file>` | no | `~/.config/swift_gate/signing.toml` | The signing setting; must live outside every checkout. A leading `~` is expanded when parsed, so `--help` shows the default symbolically. |

Each package builds into `<scratch base>/<first 16 hex of the sha256 of its resolved path>`,
so two packages never share build state and a run never writes into the checkout. Every
`swift` call passes that dir as `--scratch-path`, including the manifest dump; nothing lands in
the package's own `.build`. swift_gate creates the dir itself before the first `swift` call,
so a base it cannot write is reported as `ERROR: could not create the scratch directory:
<Class>: <reason>` (exit 2), and a stale report it cannot delete as `could not clear the
scratch directory`, rather than as a failed or unlaunchable `swift`. The base is secured
first, because `--sign` signs what is built there. Only its parent's links are resolved;
its final component is kept as given, so a link at the base is refused by a no-follow open
rather than followed to a target that would then be judged, chmodded and built in.

If the manifest stage fails before any build runs on a newly created scratch dir (for
example, inside a sandbox where neither the scratch volume nor Swift's module cache is
writable), `swift_gate` removes that newly created scratch dir and its base if empty, leaving
nothing behind in the system temp folder.

- **The base's parent, for either base,** must belong to the running user or to root, and
  may not let group or others write unless it has the sticky bit. Whoever owns the parent
  can rename the base away even under the sticky bit, and anyone with write there can
  without it; the build names the base by path, so after the check either could put their
  own in its place. The shared `/tmp` (root's, sticky) passes; another user's folder, even
  their sticky one, does not.
- **Every folder above the parent, for either base,** from `/` down, is read without
  following a link and held to the same rule: a real folder, not a link, belonging to the
  running user or to root, and not writable by group or others unless it has the sticky
  bit. Whoever could rename any of them could move the user's folders aside and put their
  own tree on the path the build names. The default macOS temp dir (`/var/folders/…/T`)
  and the shared `/tmp` pass; a folder that cannot be read is refused too.
- **The default base** falls back to the shared `/tmp` when `TMPDIR` is unset, so it is
  created, or taken and tightened, to mode 0700 through that descriptor.
- **A `--scratch-path` base** is the user's own folder and is never chmodded. Absent, it is
  created mode 0700. Present, it must be the running user's with no group or other write;
  a mode that allows either is refused naming the mode and `chmod go-w` as the fix.
- **The package's own dir** is made, mode 0700, and opened through the judged base's open
  descriptor, never by path, and without following a link. Its name is predictable, so
  while a base was open to others someone could have planted one there: a link, another
  user's folder, or a folder group or others may write is refused, never chmodded; delete
  it and run again.

A link at the base, the package's dir or a folder above the parent, a base, parent, folder
above it or package dir of another user, or a writable base, parent, folder above it or
package dir is `ERROR: could not secure the scratch directory:
<Class>: <reason>` (exit 2). `could not run swift` is kept for the driver's launch itself. Any other OS error (the `--sign` temp dir or its copy
of a product, the coverage report's read) is `ERROR: an OS error stopped the gate:
<Class>: <reason>`, also exit 2. None of these names the absolute path.

### Pruning the build folders of deleted packages

Task worktrees are throwaway, and each leaves a build folder of a few hundred MB under the
base whose package path is gone once the worktree is removed; only an outside temp sweep,
days later, would reclaim it. So each package's dir records its package's resolved path in a
marker file, `.swift_gate-package` (UTF-8, the path only), and each run, before it builds,
removes the siblings under the same base whose recorded package no longer exists. This holds
for the default base and a `--scratch-path` base alike, since both are the user's own.

- **The marker** is written only into a package dir that passed the base and package-dir
  checks in the list before this section, through that dir's open descriptor: a fresh temp
  file (exclusive, no-follow) renamed over the marker, so a link planted at the marker is
  replaced, never followed. It is rewritten only when missing or different. A marker that
  cannot be written is skipped: the dir is then only left unpruned.
- **A sibling is removed only when all of these hold:** it is a real folder, not a link,
  belonging to the running user (opened no-follow, its owner read from that descriptor); it
  holds a marker that is a regular file, not a link, whose text is an absolute path of at
  most 4096 bytes with no NUL; that path hashes, by the same rule as above, to the sibling's
  own name, so a planted or stale marker can never condemn another folder; the path is not
  found (any other error checking it keeps the folder); and the sibling is not this run's
  own package dir, even if its package vanished mid-run.
- **The base is judged again** before anything in it is removed: it is opened by path
  without following a link, and pruning is skipped entirely unless that descriptor shows a
  folder of the running user's that group and others may not write.
- **Removal** first renames the sibling, relative to the base's descriptor, to a tombstone
  named `.swift_gate-removing-` plus random hex, then checks that the tombstone has the
  device and inode of the folder judged, whose descriptor stays open from the judgment on. A
  different folder (one swapped in after the judgment) is never removed and never renamed
  back, since no exclusive rename exists and putting it back could replace an empty folder a
  new run just made; it stays as a tombstone for the outside sweep. Only a proven tombstone
  is removed, with `shutil.rmtree` relative to the base's descriptor, and only where Python
  reports rmtree resistant to a link swapped in mid-walk
  (`shutil.rmtree.avoids_symlink_attacks`); elsewhere nothing is pruned. An error on one
  sibling skips that sibling only: pruning never prints, never changes the exit code, and
  never stops the run.
- **A dir with no marker** (one built before markers existed) is left alone for the outside
  sweep, and so is a tombstone whose removal failed: its name is no package path's hash,
  so no marker can match it.
- **A package recreated at a gone path** gets a fresh dir: the old one was renamed away
  before its removal began. A run already building inside that dir when it is renamed can
  still fail; run it again.

## Discovery

- No `.swift` file and no `Package.swift` under `--path`: exit 0,
  `~/<dir>: no Swift found; nothing to gate (skipped).` (or valid JSON with
  `"exit_code": 0` and `"packages": []` when `--json` is passed).
- `.swift` files, or an `.xcodeproj` / `.xcworkspace`, that no `Package.swift` owns: exit 2,
  "swift_gate gates SwiftPM packages only: no Package.swift owns `<files>` under
  `~/<dir>`". This holds even when a package sits beside them, because a loose file no
  package builds would otherwise pass unseen.
- These two lines, and each package's `== <package>` report header, show a path under the
  running user's home from `~/` and any other path as given. The `--json` report keeps
  each package's resolved path, for a reader that opens it.
- Otherwise each directory holding a `Package.swift` is one package, gated in turn; the exit
  code is the worst package's.

The walk prunes `.build`, `.swiftpm`, `DerivedData`, the usual VCS and cache dirs, any
virtualenv, every exclude, and any other checkout below `--path` (a directory holding a
`.git` file or folder, such as a session worktree), though never `--path` itself. A
dependency checkout under `.build` is therefore never a
subject. A folder of illustrative `.swift` samples is kept out the same way, by listing it in
`[tool.swift_gate] exclude`.

## Findings

Findings print as `CODE path:line: message`, paths relative to the package; a file- or
package-level finding prints `CODE path: message`.

| Code | Meaning |
| --- | --- |
| `SWG001` | No macOS platform entry, or one whose version is not `macos_floor` exactly. |
| `SWG002` | Tools version below 6.0, a package-level language mode other than 6, or a target `swiftLanguageMode` setting other than 6. |
| `SWG003` | A `// coverage: ignore` marker without a nonblank reason. |
| `SWG004` | A reasoned marker that excludes no region, covered or not (dead). |
| `SWG005` | No code region measured under `Sources/`: the result verifies nothing. |

A failed manifest dump, build or test run is exit 1 with SwiftPM's own diagnostics. Manifest
and marker findings do not stop the pipeline, so one run reports them together with the
coverage shortfall.

## The coverage marker

Swift has no compiler-honored coverage pragma, so the gate defines one and applies it to the
export:

```swift
public func debugLabel(_ value: Int) -> String {  // coverage: ignore: a debugger-only aid
```

- A marker excludes every code region that **starts on the marker's line**.
- A marker on a line declaring `func` or `init` also excludes **every region of that function**:
  the function whose first region starts on the first line, at or after the marker, whose code
  holds `{`. A wrapped signature, whose brace sits on a later line, is reached that way.
- Only the package's own `Sources/` are scanned; test targets need no marker.
- A marker with no reason (`SWG003`) excludes nothing. A marker that excludes nothing
  (`SWG004`) is checked after the export is in, so a marker left behind after its code moved
  cannot go on claiming an exemption.

A closure inside a marked function is its own function in the export, with its own first
region, so it is not excluded by the function marker; mark its line instead.

## The floor and the language mode

The manifest is read from `swift package dump-package`. The keys, verified live on SwiftPM
with Swift 6.4:

| Key | Shape | Used for |
| --- | --- | --- |
| `name` | string | the package name |
| `platforms[]` | `{"platformName": "macos", "version": "14.0", "options": []}` | SWG001 |
| `toolsVersion._version` | `"6.0.0"` | SWG002 |
| `swiftLanguageVersions` | `null`, or `["6", ...]` from `swiftLanguageModes:` | SWG002 |
| `targets[].settings[]` | `{"tool": "swift", "kind": {"swiftLanguageMode": {"_0": "5"}}}` | SWG002 |
| `products[]` | `{"name": "hello", "targets": ["Hello"], "type": {"executable": null}}`; a library's type is `{"library": ["automatic"]}` | `--sign` |
| `targets[].type` | `"executable"` for an `.executableTarget`; `"regular"`, `"test"` otherwise | `--sign` (implicit products) |

Versions compare with trailing zero parts dropped, so a floor of `"14"` equals a platform
version of `14.0`, while `13.0` and `15.0` are both SWG001: the floor is exact, not a minimum,
because one floor for every package is the point. A null `swiftLanguageVersions` means the
tools version's default, which is 6 for tools 6.0. The deprecated `swiftLanguageVersion`
setting key is read too. A dump of any other shape, or one nested too deep for the JSON
parser, is exit 2, never read as "no platforms" and never a traceback.

## Coverage parsing

The tests run serially, as `swift test --skip-build --enable-code-coverage --no-parallel`,
because the counts are the verdict. LLVM's profile counters are plain, non-atomic increments,
and swift-testing runs a package's tests in parallel in one process unless the flag is passed
(SwiftPM's help says `--no-parallel` is the default, which is true of XCTest only). Two tests
entering one function at once can lose an entry increment, and a region counted by
subtraction from that counter, such as a ternary's last arm, then reads 0: a miss the tests did
cover, which passes on a rerun. Measured on a stress package, 8 parallel tests of a million
calls each recorded 3.9 to 4.7 million entries; serially, exactly 8 million every run. A test
that itself calls the code from several tasks at once can still race its own counters, so
keep the coverage-bearing calls of a concurrent test on one task.

After the test run, `swift test --show-codecov-path` names
the export; with the build layout of current SwiftPM it sits under
`<scratch>/out/Products/Debug/codecov/`, not `.build/debug`, which is why the path is asked
for rather than assumed. The gate takes the last line of that output that is an absolute path
ending in `.json`, so a line SwiftPM prints around the path is never read as it: a run that
found the package's lock held by another SwiftPM process prints "Another instance of SwiftPM
is already running ..., waiting until that process has finished execution...", waits, and then
names the path. With no such line the gate fails with no coverage report and shows the whole
output. That line is output, not a promise, so it is read only when it resolves (symlinks and
`..` followed) to an existing file inside the run's own scratch dir; a path anywhere else, a
missing file, or a symlink loop is likewise no coverage report, and no file outside the
scratch dir is ever read as one. Every `codecov/*.json` under the scratch dir is deleted before the test
run, so a run that writes no fresh report fails instead of reading an old one. SwiftPM's
dependency folders there (`checkouts`, `repositories`, `artifacts`) are skipped, since a
file a dependency commits under its own `codecov/` folder is not a report.

The export is `llvm.coverage.json.export` 3.0.1. Each `data[0].functions[]` entry carries
`filenames` and `regions`, and each region is the 8-tuple `[line_start, col_start, line_end,
col_end, count, file_id, expanded_file_id, kind]`, where `file_id` indexes that function's
`filenames`. The gate keeps:

- regions whose file lies under the package's `Sources/` and under no exclude, which drops the
  test targets, dependency checkouts and the SwiftPM-generated test runner;
- code regions only (`kind == 0`): expansion, skipped, gap and branch regions are not code a
  test runs.

A span reported more than once counts once, covered if any report of it ran. Percent is
covered over total after marker exclusions; each uncovered region prints as `file:line:col`.
An export of any other shape, one nested too deep for the JSON parser, or one naming a file
whose path cannot be resolved (a link loop), is exit 2, never a traceback.

## Configuration

```toml
[tool.swift_gate]
macos_floor = "14"
exclude = ["samples"]
```

Read through `pyproject_config` from the nearest `pyproject.toml` at or above
`--path`. That file answers even when it lacks the table: it is never walked past, so a
pyproject above the checkout cannot supply the floor. `exclude` entries are relative to that
file's directory; `macos_floor` is a string. A config error names the file relative to
`--path`, never by its absolute path.

## Signing

`--sign` adds one stage after the coverage verdict. The identity is a local setting, kept
outside every checkout so it is never committed, and a missing one is reported and passes.
Off, the stage does not run and the setting is not read. On, it reads the setting first, before any build:

```toml
# ~/.config/swift_gate/signing.toml, by default: never inside a checkout
identity = "Apple Development: Example (ABCDE12345)"
```

- **Where it may live.** Two `git` questions name the checkouts. In `--path`,
  `git rev-parse --show-toplevel` names the target's checkout and
  `git worktree list --porcelain` names every worktree of it. From the setting path's
  nearest existing directory, `git -C <dir> rev-parse --show-toplevel` names any repository
  holding the setting itself: the target's, a nested one, or an unrelated one such as a
  dotfiles checkout of the home directory. A setting path at or under any of them is exit 2,
  "the signing setting must live outside every checkout", even while the file is
  absent, because a file created there later is one `git add` from a commit.
  - A root matches by spelling and by file identity, so `~/Code/signing.toml` is refused
    for a checkout at `~/code` on a case-insensitive volume.
  - The file read is the resolved path the check accepted, not the path as given. It is
    opened without following a link and without blocking, and read only from a regular
    file of the running user's, with no group or other write, of at most 64 KiB
    (`SETTING_MAX_BYTES`). A link swapped in, a FIFO or folder, another user's file, a
    writable mode (named, with `chmod go-w` as the fix) or a larger file is exit 2.
  - Only git's "not a git repository (or any of the parent directories)", or "(or any
    parent up to mount point", means there is no checkout to refuse. Any other failure
    (dubious ownership, a corrupt or unreadable `.git`, a `.git` file naming a folder that
    is gone), a `git` that cannot run or times out, or a failed worktree list is exit 2
    rather than a skipped check.
  - `git` runs without any repository-local variable (the list
    `git rev-parse --local-env-vars` prints, kept as `GIT_LOCAL_VARIABLES`) and without
    `GIT_CEILING_DIRECTORIES`, so a gate launched from a git hook, or under a ceiling or a
    redirected index, object store or config, still asks about the real paths, and with `LC_ALL=C`, so the "not a git repository" match
    holds in a translated session.
  - These git rules, and the bound on one git query, are defined once in
    `src/swgate_signing.py` (`git_environment`, `is_not_a_repository` and
    `GIT_TIMEOUT_SECONDS`), and signed_app's checks use the same ones.
- **Absent:** each package reports `signing: not configured (<path> absent)` and passes.
- **Malformed** (not TOML, not UTF-8, a missing, empty or non-string `identity`, or one
  holding a control or format character such as a NUL, a terminal escape or a
  bidirectional override): exit 2. No message quotes the file's content.
- **Configured:** only a package whose verdict passed is signed; a failed one reports
  `signing: skipped, the gate already failed`. The executables are the dump's `products[]`
  of type `executable`, then each `targets[]` of type `executable` that no declared
  executable product names: SwiftPM builds an implicit product of the target's own name for
  it. None is `signing: nothing to sign`. The product dir is asked of SwiftPM
  (`swift build --show-bin-path` with the same `--scratch-path`), never assumed, since its
  layout varies by toolchain. Each product is copied to a temp dir, and the copy gets,
  from `/usr/bin/codesign` by absolute path (`swift` and `git` stay PATH lookups),
  `codesign --force --sign <identity> --timestamp=none`, then
  `codesign --verify --strict --verbose=2`. Either nonzero is exit 1 with codesign's
  redacted output; `codesign` that cannot run is exit 2, named by the error's class and
  the OS's reason only (`FileNotFoundError: No such file or directory`), since the
  exception's own text carries codesign's path.
- **Shown, never in full.**
  - The identity prints as its first word plus `…` (`Apple…`), the word cut at a colon
    inside it (`Foo:Bob (<ID>)` prints `Foo…`). A one-word identity (a SHA-1 hash, a bare
    team ID, the ad-hoc `-`) has no safe prefix and prints as `<identity>…`.
  - codesign's output is redacted whatever the identity, because an ambiguous identity makes
    codesign echo the full common name of every certificate it matched, and every
    `findIdentity` message opens with the identity exactly as configured (as Mac Roman
    mojibake of its UTF-8 bytes when it is not ASCII). So the identity, in both spellings,
    is masked first, before any pass could break it up and leave its name behind, and
    shows as its rendering wherever the passes leave it whole. Every identity is masked
    but the ad-hoc `-`, a bare known certificate type, which holds no name, and a
    known-type common name with one team ID, which the passes below already handle. An
    identity its rendering shortens is masked everywhere it appears. One that it does
    not (a one-word identity of a few characters, such as a self-made `Bob`) is masked
    only where codesign echoes it, before a colon and a space at a line's start or after
    a blank, or as a whole quoted string, and shows there as `<identity>…`; the same
    letters inside a longer word or a path are left alone. Then, line by line:
    - A `<Type>: <Name> (<ID>)` common name whose type is a known certificate type keeps
      only that type (`Apple Development: …`), the name running to the nearest team ID even
      when it holds a colon, a parenthesis or a quote. The label is kept only where a
      common name is known to start: at the line's start, after one-token diagnostic
      prefixes (`codesign: Apple Development: …`), or quoted as an item of codesign's own
      `(matches "…" and "…"` list. Anywhere else a known type may sit inside a longer name
      (`Custom: Bob Mac Developer: …`), and keeping its label would print the name to its
      left. The known types are a deliberately closed list, held once as
      `CERTIFICATE_TYPES` in `src/swgate_redact.py` and pinned by a test, so it is not
      restated here.
    - On any line still holding a raw team ID, with or without a space before it, the
      text from the line's first colon back to the last quote before it (past any blanks),
      through the line's last team ID, becomes `…: …`, kept labels included. The colon may
      be followed by anything (a space, a tab, the name itself), and the type before it
      may hold any character, so a type of any spelling goes with its name.
    - Every quoted item of codesign's `(matches "…"` list, in either of its formats, that
      is not a kept label becomes `"…"`, team ID or not. An item runs to the last quote
      before the next item (an `and` and a quote) or the line's end, never to the next
      quote or to the first `" in` or `")` after it, since a common name may hold any of
      them. When that quote is followed by anything but codesign's own `in <keychain>`
      or `)`, the
      item runs on to the next item or the line's end. The only cost is over-redaction:
      a keychain path holding a quote is taken with the item. The common name before
      `: this identity cannot be used for signing code`, which codesign prints unquoted,
      becomes `…` too.
    - Each remaining parenthesized ten-character team ID becomes `(…)`, and the
      identity's own team ID goes wherever it survives.

    Every pass runs in linear time, and each widening can only over-redact, never leak a
    name: an ambiguity list mixing a known type with an unknown one prints only `…: …")`.
    A test runs a frozen copy of the earlier redaction beside this one over generated
    lines and fails on any name the earlier one removed and this one keeps. A common
    name broken across two lines is not handled. Only a self-made certificate's name can
    hold a line break, because codesign itself never wraps its output on a pipe. The
    ad-hoc `-` is never masked, so it leaves codesign's own `--flags` intact.
  - Every path under the running user's home, in swift_gate's own signing messages and in
    codesign's output, prints from `~/`, so the signing part of a log pasted into an
    issue carries neither a team ID nor the home directory's layout. The home is matched
    as given and resolved, so a resolved path under a symlinked home prints from `~/`
    too. SwiftPM's and swiftc's build and test output is printed as they wrote it,
    absolute paths included.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Every package clean, or nothing to gate. |
| `1` | A finding, a failed dump, build or test run, no coverage report, a timeout (naming the stage), coverage below `--min-percent`, or with `--sign` a failed `codesign` sign or verify. |
| `2` | Could not run: not macOS, no toolchain, Swift outside any SwiftPM package, a missing or malformed `macos_floor`, unreadable config, an untrusted dump or export, a scratch dir that cannot be created, secured or cleared, any other OS error, or with `--sign` a malformed signing setting, one inside a checkout, a `git` that cannot answer, or no `codesign`. |

## Example

`tests/fixtures/floorpkg` is a library at the macOS 14 floor with one function of three
outcomes, fully tested, and one reasoned function marker. Gated from a copy beside a
`pyproject.toml` carrying the floor:

```text
== <tmp>/floorpkg
PASS: 0 finding(s), region coverage 100.00%
Gated 1 SwiftPM package(s) at >= 100% regions.
SWIFT_GATE FINAL RESULT: PASS
```

With the `zeroIsZero` test removed, the same run fails and names the region that test reached:

```text
== <tmp>/floorpkg
miss Sources/Floor/Floor.swift:13:23
region coverage 83.33% < 100%
FAIL: 0 finding(s), region coverage 83.33%
```
