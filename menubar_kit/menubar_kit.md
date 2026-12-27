# menubar_kit

The menu-bar trays' shared kit: a Python half for layout, build, install, and status, and a
Swift half for the shared menu rows.

Each tray used to carry its own copy of the generic half: the layout file, the build, the
agent install, and the status report. The copies drifted, and a fix to one never reached
the others. The kit holds that half once, parameterized by each app's own `layout.json`, so
a new tray starts with a command line of its own and no copies. Nothing in the kit names an
app: an app passes its layout file, its Swift package folder, its settings document, its
environment, and its messages.

## Python half

`menubar_kit.py` is the way in: importing it puts `src/` and the shared libraries
(`atomic_write`, `launchd_agent`, `status_report`, and `signed_app` with its own libraries)
on `sys.path`.
It has no command line. The library lookup reads three ancestors from the file that asks
(the kit's `src/`, the kit's folder, and the project root, where every library sits),
never a folder above the root. Every module takes an
`app_host.Host` (signed_app's injectable process facts) and never wraps it.

| Module | Surface |
| --- | --- |
| `mk_layout` | `BASE_KEYS`, `OPTIONAL_KEYS`, `LayoutError`, `Paths`, `Layout`, `load_layout` |
| `mk_libs` | `library_dirs`, `install` |
| `mk_bundle` | `BundleOptions`, `DEFAULT_OPTIONS`, `HOMEBREW_RUNTIME_RESOURCE`, `ResourcesFor`, `build_bundle`, `run_build`, `info_plist`, `scratch_path`, `read_identity`, `validate_homebrew_runtime` |
| `mk_agent` | `AppInstall`, `PATH_VALUE`, `build_agent_path`, `install_app`, `switch_on`, `uninstall_app`, `confirm_running`, `agent_plist` |
| `mk_retire` | `MAX_PLIST_BYTES`, `check_retired_names`, `retire_bundles` |
| `mk_switch` | `EXIT_CANNOT`, `switch_agent`, `switch_own`, `report_unbuilt`, `report_failure` |
| `mk_status` | `SIGNER_MISMATCH`, `process_judgment`, `check_switch`, `check_agent`, `check_app`; re-exports `status_report`'s `Reason`, `StatusReport`, `Row`, `off_report`, `report_json`, `format_lines` and its constants |

### The layout file

The layout holds the ten base keys (`BASE_KEYS`) plus the optional `app_dir`
(`OPTIONAL_KEYS`, a home-relative folder such as `Applications` that `Paths.app_dir` and
`Paths.app_bundle` use while `Paths.legacy_bundle` stays in `data_dir`), and nothing else,
unless the app declares more: `load_layout(path, name_keys=..., path_keys=...)` accepts
exactly the base keys, optional keys, and those, checks each declared key as a name (one
path part) or a home-relative path with no `..`, and returns the app's own values in the
read-only `Layout.extras`. A missing key, an undeclared key, an absolute path, or a name
with a slash is a `LayoutError`. The sample `samples/layout.json` is a fake app's layout,
for reading and for the tests; copy it to start a new app's.

### Build, install, status

- `run_build(host, layout, package, out_dir, sign=..., options=...)` compiles the Swift
  package folder the app names, assembles the bundle, and with `sign` signs and verifies
  it. When `signing.toml` is absent, `read_identity` falls back to ad-hoc signing (`-`)
  with a warning on stderr; a malformed or in-checkout file is still refused.
  `signing_config` (a tray's `--signing-config`) names another setting for this one build,
  a release build's Developer ID identity, say; an absent one is then refused, never
  signed ad hoc, and so is one named with `sign` off. A signed
  build makes a missing output folder 0700 and refuses one another user, or anything above
  it, could change, before anything compiles.
- `options` is the app's `BundleOptions`, `DEFAULT_OPTIONS` by default: the hardened
  runtime on the signature (`hardened_runtime`, off unless the app asks), optional
  `entitlements` and `secure_timestamp` (`--timestamp`, refused with ad-hoc signing), an
  Automation prompt and further Info.plist keys (`automation_prompt`, `plist_extra`,
  merged last and plain values only), `resources`, called with the host and the scratch
  folder after the compile to name the files copied into `Contents/Resources/` (an icon,
  say), and `homebrew_runtime`, which validates and writes `homebrew-runtime.json` inside
  `Contents/Resources/` (sorted ASCII JSON, zero build-machine paths) before signing. The defaults build the plain menu-bar bundle. An app passes one constant
  to both its build mode and its install, so the two always sign alike.
- `install_app(host, layout, package, ...)` takes the app's `AppInstall` last. It builds
  in a staging folder with that value's `bundle` options, then swaps the bundle in under a
  stopped agent, writes the settings (mode 0600, atomically), loads the agent with its
  `environment` beside PATH, and polls until the app runs. Exit 0 once it runs, 1 when it
  never does. The settings are its `settings`, or, with its `settings_for`, made from the
  staged bundle's designated requirement, read before anything running is touched, so the
  app can record its signer; an `AppInstall` takes exactly one. Its `stopped_note` ends any
  error raised after the old app was stopped. `switch_on` and `uninstall_app` are the
  app's enable and uninstall modes.
- Before building, `install_app` validates `paths.app_dir` with
  `app_location.require_app_folder` (never calling `make_private` on it), registers the
  swapped bundle with LaunchServices (`app_location.register`), and after confirming the
  app runs, retires any earlier copy at `paths.legacy_bundle` when the two bundle paths
  differ (`app_location.retire_legacy`). `uninstall_app` keeps the app in `paths.app_dir`
  and its settings in `paths.data_dir`.
- `AppInstall.retired_bundles` lists the bundle folder's earlier names (its `app_name`
  before a rename). Once the new bundle is swapped in and its agent loaded, each such
  folder is removed when it is a real folder whose Info.plist `CFBundleIdentifier` is the
  layout's `bundle_id` and it is not the live bundle under another spelling (a volume
  that ignores case resolves a name differing only in case to it); anything else is kept
  with a `WARNING:` line, and a removal the file system refuses is a warning too, never a
  failure. A name that is not one plain path part is a `ValueError` when the `AppInstall`
  is made.
- `switch_agent(host, layout, label, tool=..., prefix=..., on=...)` and
  `switch_own(host, layout, tool=..., on=...)` are the switches the app itself runs, through
  its command line: each prints one outcome line on stdout, which the app shows,
  `<tool>: switched on|off [<label>]` and exit 0, or `<tool>: could not switch on|off:
  <reason>` (and an `ERROR:` line on stderr) and exit 2. `tool` is the app's command name.
  `switch_agent` switches only labels in the `prefix` family (name parts and a trailing
  dot), never the app's own label (`switch_own` is that, keeping the agent loaded when off,
  since the app runs it on itself), and only one with a plist installed. It refuses every
  label outside the family the app passes, so a narrow family such as `local.example.`
  keeps it off system, vendor, and other projects' agents, while `local.` alone is every
  local agent. `report_unbuilt` is the outcome when no host could be built.
- The status checks each return rows and reasons, and an app composes them with its own
  into a `StatusReport` whose `tool` is its name. `check_app` takes the bundle path, and
  optionally the executable's name (else any file under `Contents/MacOS` will do), the
  designated requirement the app recorded at install (a valid signature by another signer
  then reads `signer does not match`), the row to show for a good signature when none was
  recorded (`unpinned`, else `signed`), and `legacy=(legacy_bundle, bundle_id, plists)`
  to append an attention reason when an earlier copy still sits in the data folder. `format_lines` leads its verdict line with the
  report's tool name, or the `stem` an app passes. `report_json` is the object a client
  reads: format 1, tool, exit code, verdict, summary, rows, reasons.
  An app composes them in this order: `check_switch` first (a switched-off agent is the
  `off_report`, ahead of every other check), then a missing agent plist reads "not
  installed" as a cannot-judge reason and stops, then `check_agent`, `check_app` and the
  app's own checks. Pass `check_agent` the reasons `check_switch` gave, as `switch=`: when
  the switch read ran out of time, an absent agent may just be switched off, so it is a
  timeout too and never a fault.
- **A slow answer is not a broken tray.** A launchctl print, a switch read, or a codesign
  check that runs past its bound here (`CALL_TIMEOUT_S`, `VERIFY_TIMEOUT_S`, which together
  keep a status whose every call hangs inside its caller's 90 s) is a cannot-judge reason marked `timed_out`, never "needs attention". With nothing else
  wrong the status exits 75 (`EXIT_TIMED_OUT`): ran out of time, ask again. A real problem
  beside it keeps its own code, so 1 wins over 75. A switch read that failed for any other
  reason still needs attention. Either way the switch is taken as on, so the later checks run.

### What stays app-specific

- The settings document: its keys, its reading back, and the checks of what it names.
- The marks drawn in the bar, and the values of the app's `BundleOptions`: its Info.plist
  keys beyond the menu-bar app mark (an Apple-events or local-networking reason), its
  icon, and whether it signs with the hardened runtime.
- The agent's environment (XDG homes, scratch routing) and the install's own refusals.
- The command line, its modes and its messages, and the Swift package itself.

### Verifying by hand

Load the sample layout and print its derived paths:

```bash
python -c "import sys; sys.path.insert(0, 'menubar_kit'); import menubar_kit, mk_layout, pathlib; \
print(mk_layout.load_layout(pathlib.Path('menubar_kit/samples/layout.json')).paths(pathlib.Path.home()).launch_agent_plist)"
```

The path ends in the agent folder, then `local.example.menubar.plist`. The agent names its
own app (`AssociatedBundleIdentifiers` holds the layout's `bundle_id`), so Login Items lists
the tray under its own row rather than the signing certificate's name.

## Users

- The Dock app's kit, `page_app_kit`: its Swift package, `page_app_kit/app`, depends on
  this kit's Swift package for its process runner and views.
- Every other package that depends on the kit's Swift half. Those above are only the first
  ones; `git grep -l 'menubar_kit/swift' -- '*Package.swift'` lists them all.

## Swift half

The SwiftPM package at `swift/` (macOS 14 floor, Swift language mode 6) ships two products.

### MenubarKitCore

Pure types, tested to 100% region coverage by `swift_gate`:

- `HomebrewRuntime`, `HomebrewRuntimeSpec`, `ResolvedHomebrewRuntime`, and
  `HomebrewRuntimeError`: pure portable Homebrew runtime discovery from sealed
  `homebrew-runtime.json` inside `Contents/Resources/`. Validates formula names and `libexec/`-scoped
  relative paths (rejecting `..` traversal and absolute paths), searches
  `/opt/homebrew/opt/<formula>` then `/usr/local/opt/<formula>`, synthesizes a deduplicated
  child `PATH` prepending `<prefix>/bin` and Homebrew's `bin`, and provides
  `loadWithFallback` so local `settings.json` always takes precedence over bundled
  Homebrew metadata.
- `Light` (`good`, `attention`, `failed`, `unknown`, `finding`, `off`, `waiting`) with a VoiceOver
  `spokenName` (`finding` reads `finding`). `finding` is something found, such as a new
  fuzz finding or a believed lead: neither an error nor a warning. `waiting` is a check that
  was asked, is slow, and has never answered (`Standing.waiting`): never colored or counted.
- `Light.rank`: how bad a light is, worst first: `failed` 0, `attention` 1, `unknown` 2,
  `finding` 3, and `good`, `off`, and `waiting` 4. Trays sort and pick their worst light by
  it rather than keeping rank switches of their own, so blue shows on the bar only when nothing else
  is wrong.
- `Light.isProblem` (every light but `good`, `off`, and `waiting`), `Light.worst(_:)`, and
  `Light.storedName` with `Light(storedName:)`: the name a light is kept under between
  launches, never its rank, which moves whenever a light is added.
- `Problem`, `Acknowledgments`, `AbsentRow`, `AcknowledgmentStore`,
  `UserDefaultsAcknowledgmentStore`, `ProblemSplit`, and `Cause`: how a tray lets the user
  clear a problem (*Clearing a problem*, below).
- `ConfirmDialog(title:text:action:destructive:)`: the question asked before an action, and
  `ConfirmDialog.switchOn(_:detail:)`, the one asked before a switch-on.
- `BarState` and `BarDot`: the count beside the glyph (none at 0, `99+` past 99) and the dot
  for the worst light. `BarState(problems:worst:)` maps `failed`, `attention`, `unknown`, and
  `finding` to the dot of the same name; `good`, `off`, `waiting`, and no light draw no
  dot. `BarDot` has a `waiting` of its own (green, work waiting for review), which a
  tray passes directly via `BarState(count:dot:)`.
- `WhenEmpty` and `SectionFill`: what a menu section shows with no rows. `WhenEmpty` is
  `.hide` (the whole section, divider included, is left out) or `.message(String)` (the
  heading over a `MessageLine` with that text). `SectionFill.decide(isEmpty:whenEmpty:)`
  is the pure decision `MenuSection` switches on: `.content` when the section has rows,
  else `.hidden` or `.message(text)`.
- `BarCountFit`: the bar label's arithmetic. `size` gives the glyph alone with no count,
  otherwise the glyph, `countGap`, and the measured count width rounded up. `countRect`
  gives where the count is drawn. The label is exactly as wide as the count shown rather
  than reserving a slot as wide as `99+`, which would leave a visible gap after each
  one-digit count. The bar may shift when the count gains or loses a digit.
- `StatusTime.text`: a status time as `2:15 PM`, `yesterday 2:15 PM`, or `Nov 22 2:15 PM`,
  read on the Gregorian calendar in the caller's time zone whatever the user's calendar is.
- The seams, `Command`, `CommandOutcome`, `CommandRunner`, `MenubarClock`, and
  `Cancellable`, which an app's core is written against and its tests fake. A fake
  `MenubarClock` must implement `now` and also `repeating(every:_:)` and `once(after:_:)`.
  An exit is `exited(code:output:errorTail:)`: `errorTail` is the last non-empty line the
  command wrote to standard error, cut to 200 characters (`CommandOutcome.errorTail(from:)`),
  or empty, so an app can show a reason when standard output holds none.
- The warden family's frame: `WardenMark` (the 24-unit grid, the shield as a
  `WardenShape` of `WardenStep`s, both cracks, `crackPath(_:)`, and the cracks' width, caps
  and joins) and the `WardenSign` protocol, through which a tray passes only its own sign:
  `cutStrokes` (cut in the cracks' stroke), `cutAreas` (cut), and `fillBacks` (filled back
  after every cut).
- `agentSwitchLimitSeconds`: how long a tray lets a command that switches an agent run, for
  `switch_agent` and `switch_own` alike. A switch is a chain of launchctl calls of up to a
  minute each, and one stopped partway leaves the agent half switched, so every tray should
  pass this rather than a limit of its own. `test_mk_switch_limit.py` times the slowest
  switch that still works against it.
- `AgentSetting(label:name:confirmOn:)`: one agent a tray's Settings switch, decoded from
  the settings document's `{label, name, confirm_on}`; `confirmOn` asks before switching on.
- `LaunchdOverrides`: `command(uid:)` (the read-only `launchctl print-disabled gui/<uid>`),
  `parse(_:)` (label to disabled, every other line skipped), and `isOn(_:in:)` (on unless an
  override disables it), so a switch shows where launchd left it. The query may take
  `timeoutSeconds`, a minute, since a busy machine answers late.
- `Patience(limitSeconds:)` and `Standing`: what a tray that polls live shows for a check
  that may be slow. Feed it `answered(_:at:)` with each answer the check itself gave, a real
  failure among them, and `slow(at:)` when the check timed out. A slow check is `.held` with
  its last answer, good or bad, and that answer's age: a failing value is held as it is, and
  the tray colors the row by it. A check that has never answered is `.waiting`. Either turns
  `.overdue` from `defaultPatienceSeconds` (an hour) after the last answer, or after the first
  slow check when there was none. `now` is seconds on one clock; a clock set back never
  lowers the age, and counting goes on from there. Pass `MenubarClock.now`: the live
  `RunLoopClock` reads `systemUptime`, which stops while the Mac sleeps, so a night asleep
  adds nothing to an age and awake stretches still add up to the limit. An age is thus time
  awake; show an answer's own date where a row says when it came. An `.overdue` that holds a
  failure keeps that failure's color, since the failure still stands; one that holds a good
  value, or none, is attention. Persist nothing: a restarted tray waits
  again.
- `BarSpeech.describe(app:state:phrase:)` and `CountPhrase(singular:plural:)`: the bar
  label's spoken words. With a count, `<App>: <count> <phrase>`, where only a bare `1`
  takes the singular (`99+` is plural) and the dot never changes it; with none, by the dot:
  `<App>: all clear`, `alert`, `status unknown`,
  `failed`, `to triage`, or `waiting`. Each tray passes its
  own phrase.
  `BarSpeech.words(for:)` gives the dot's words alone, without the prefix, for a tray that
  speaks its own line first.
- `MenuWords`: the words every menu shares. `moreOnPage(_:)` (`3 more on the page`, the
  note for rows only the page shows), `more(_:noun:)` (a fold-out's `3 more`, or
  `3 more healthy` with a noun), `noPageYet` and `pageTrailing(hasPage:)` (a page action's
  trailing text while there is no page), `switchTrailing(pending:)` (`switching…` beside a
  switch whose command still runs), `shortcutLabel(_:)` (`⌘Q`), and the words, tooltips,
  and spoken labels of Acknowledge, Undo, Acknowledge all, and `Acknowledged (3)`.
- `LoginToggle`: Start at login's `command(python:menubar:turnOn:timeoutSeconds:)` (the
  tray's `menubar.py --mode enable|disable`) and `quitsAfter(turningOn:)` (switching it off
  quits the app once the command took).
- `PageOpenRoute` and `PageLinkDecision`: pure routing for menu clicks and in-window link
  clicks. `PageOpenRoute.classify(path:)` routes `.html` and `.htm` paths (case-insensitive)
  to `.inAppHTML` and everything else to `.external`. `PageLinkDecision.decide(target:current:
  readAccessRoot:)` allows same-file fragments and local HTML under `readAccessRoot` in place,
  reloads cross-root local HTML with updated read access, sends `http`/`https` and local
  non-HTML files to `.openExternal`, and cancels unknown schemes.
- `DockPolicy`, `PageWindowPhase`, `PageWindowTransition`, `PageWindowState`, and
  `PageWindowTitle`: pure lifecycle state for the tray's single status window and its Dock
  icon. Opening transitions `dockPolicy` from `.accessory` to `.regular` once (showing
  `.showing` or `.missing`), `fileAvailabilityChanged(exists:)` flips between `.showing` and
  `.missing` while open, and closing returns `dockPolicy` to `.accessory`. `PageWindowTitle.
  format(appName:pageTitle:filePath:)` formats `<appName>: <pageTitle>` (or `<appName>` when
  identical), falling back to the file basename.
- `FileFingerprint`, `PageReloadAction`, and `PageReloadTracker`: stat-based fingerprint
  filtering for parent-directory file watches so writes to sibling files (`status.json`,
  `tray.json`) never trigger spurious reloads while changes or disappearance of the displayed
  HTML file yield `.reload` or `.becameMissing`.
- `NotificationsPermissionFile`, `AlertNotice`, and `AlertURL`: pure native-notification
  handoff types. `NotificationsPermissionFile` names `app-notifications.json` (derived in a
  state directory or beside a state file) and encodes `{"allowed": <bool>}\n`. `AlertNotice`
  names `alert-notice.json` and parses JSON payloads up to `maxBytes` (16 KiB) with non-empty
  `id`, `title`, and `message`. `AlertURL` strictly matches `<scheme>://alert` (or with a
  trailing slash) case-insensitively with no user, port, query, fragment, or extra path.

### MenubarKitViews

The views and AppKit drawing the kit trays share, excluded from coverage because they
only draw (`[tool.swift_gate] exclude`):

- `BarCountText`: the count in the menu bar's font, measured with AppKit and handed to
  `BarCountFit`, so every count tray sizes and draws its bar label alike (`labelSize`,
  `draw`).
- `MenuStack`, `MenuSection`, `MenuGroup`, `SettingsStack`, and `MenuLayout`: the menu's
  frame, which owns every gap, so no tray picks a spacing number. `MenuStack { ... }` is
  the outer stack: children 6 apart, inset 6 sideways and 4 above and below.
  `MenuSection(header:rows:isEmpty:whenEmpty:content:)` draws a bare `Divider()` in that
  stack, then its heading and rows in a stack of their own. `isEmpty` and `whenEmpty` are
  required, so no section is built without saying what it shows when empty: with no rows,
  `.hide` draws nothing at all, divider included, and `.message(text)` draws the divider,
  the heading, and a `MessageLine(text)`, decided by `SectionFill`. The rows are set by a
  `SectionRows` kind, so a tray names a kind and never a number: `.standard` (the default;
  health and status) is rows 4 apart, inset 2 above and below; `.tight` (compact
  waiting rows) is rows 2 apart with no inset.
  `MenuGroup { ... }` is an unheaded group of action rows: a bare divider, then the rows
  straight in the outer stack. `SettingsStack { ... }` holds the Settings disclosure's groups,
  2 apart, indented 10 and inset 2. `MenuLayout` names every number, and `MenuLayout.width`
  (420, also `MenuStack.width`) is every tray's menu width.
- `TitleRow`: the app name and its version.
- `SectionHeader` and `LeadingColumn`: a Settings group's heading with a dividing line
  above it, and the width and gap that line a health dot up under an action's icon. The
  Settings headings keep that line. A menu's own sections take their heading from
  `MenuSection`, whose divider sits in the outer stack, and never put a `SectionHeader`
  inside one, which would draw two lines.
- `MessageLine(_:)`: a line standing in for a section's content, such as `Nothing waiting`:
  menu size, gray and italic, inset 10 at the sides and 4 above and below, shared by every
  tray.
- `StatusRow`: a label and its value, the value orange when `warn`.
- `HealthRow`: a `Light` dot (green, orange, red, gray, blue for `finding`, a hollow
  ring for `off`, or a short gray dash for `waiting`), then three columns: the name (fixed
  `nameWidth`, tail-truncated), the detail (filling the middle, one line), and an optional time (fixed `timeWidth`, right-aligned, monospaced
  digits). With no time there is no time column and the detail spans it, so agent rows get
  the wider detail while names still start in line; the view is the only place this lives
  (a one-line `if`, no logic worth a Core helper). The tooltip is `help`, else the detail and time.
- `LightDot(light:)`: `HealthRow`'s dot on its own (7 points; the hollow ring for `off`), read
  aloud by the light's spoken name, for a tray's own views so they draw the dot the menu rows
  do.
- `ProblemRow`, `AcknowledgeControl`, and `RowAction`: a row that can be a problem. A
  problem, an acknowledged row, or one with actions has the light, name, time, and
  Acknowledge or Undo on its first line. Under the name comes the reason, on at most two
  lines, with the row's `actions` as small worded buttons at its right, or under it when they
  do not fit. Any other row is one `HealthRow` line. The tooltip always holds the whole
  reason. A click on the row's text opens `path`; the buttons sit beside that target, never
  inside it. An acknowledged row (`.undo`) is drawn quiet, in place. While a `RowAction` is
  `pending` its button reads `Running…` and is disabled, and the reason stays. Every
  `ProblemRow` keeps the icon button's column, so draw every row of such a section as one,
  the healthy ones too: a plain `HealthRow` has no such column, and its time would sit 28
  points further right.
- `AcknowledgeAllItem(offered:count:action:)` and `AcknowledgedGroup(count:content:)`: the item
  under a section's problems, `Acknowledge all (9)`, folded ones counted, and the folded group of acknowledged ones, which draws its own
  divider and nothing at zero. `AcknowledgeButton` and `UndoButton` are the buttons alone,
  for a tray's own row.
- `MenuItem`: a highlighting menu row with an optional symbol, detail, trailing text
  (italic, secondary, right-aligned: a progress word such as "Checking…"), and disclosure
  chevron. It calls the `closeMenu` environment value before it acts unless `closes` is
  false. An optional `shortcut` key is a Command-key equivalent, its label (`⌘Q`) shown last
  on the row and turning white under the highlight as the row's other trailing text does.
- `OpensPage(path:content:)` / `OpensPage(onOpen:content:)`: the click wrapper for a row that opens
  a page, a log, or an interactive window. It closes the menu and opens `path` through
  `MenuActions.open` (or runs `onOpen`); with neither it is inert (the content alone, no button,
  no highlight). `ProblemRow` accepts either `path:` or `onOpen:`.
- `MoreOnPage(count:path:)`: the `N more on the page` `NoteLine`, inside `OpensPage`.
- `CappedRows(_:alwaysFolded:id:noun:light:quiet:content:)`: a section's rows in a compact
  scrollable box capped at `MenuFit.sectionScrollHeight` (worst live rows ranked first when
  `light` is given), with any explicit `alwaysFolded` rows kept behind a `FoldDisclosure`.
- `ScrollableRows(_:id:maxHeight:content:)`: all of a section's rows in a bounded vertical
  `ScrollView` rather than behind a `"N more"` fold, sizing to its rows until `maxHeight`
  (defaulting to `MenuFit.sectionScrollHeight`) and scrolling past it.
- `FoldDisclosure(count:noun:content:)`: a disclosure `MenuItem` titled `N more` (or with
  the tray's noun) that shows its rows under it while expanded, scrolling past
  `MenuFit.foldHeight`. `CappedRows` draws it.
- `PageAction(title:symbol:path:)`: a page action, disabled with `no page yet` as its
  trailing text while `path` is nil, never hidden.
- `BarLabelDrawing` and `BarLabelImage`: the bar label. `BarLabelDrawing.image(for:template:
  spoken:)` draws a `BarState` beside a tray's template glyph (the count from
  `BarCountText`, the dot from `tintAndDot`, red for failed, orange for attention, gray for
  unknown, the system blue for finding, through `color(of:)`), a template image until a dot
  shows. `BarLabelImage(state:template:spoken:)`, or `(image:spoken:)` for a label drawn otherwise, is the
  `MenuBarExtra` label: the image with `spoken` as the SwiftUI image's accessibility label.
  Its pixels are checked by `MenubarKitViewsSmokeTests`.
- `SwitchRow`: a mini switch that shows what the tool last said, never the click. While its
  command runs (`pending`) the row reads `switching…` and is disabled, so a switch that takes
  minutes says so and cannot be flipped twice; the tray's own state refuses a second flip too.
- `NoteLine`: a small secondary line under a row, indented to its title: a failed action's
  or switch's line, a settings problem, or an overflow count, so every tray shows a
  failure alike.
- `WardenMarkDrawing.draw(in:rect:sign:)`: the frame and a `WardenSign` into a flipped
  context, the cuts erased with the clear blend inside a transparency layer of their own, so
  they remove only the shield. Its pixels are proven by `MenubarKitViewsSmokeTests`.
- `PagePresenter`, `ActivationPolicySetter`, `ExternalOpener`, and `LiveHostSeams`: the
  presentation seam for in-app status pages (`showPage(at:)`), plus injectable activation-policy
  and external-opener seams so smoke tests verify Dock toggling and external handoffs without
  mutating the host. Today backed by `PageWindowController`; a future native `status.json`
  window plugs into the same `PagePresenter` protocol.
- `PageWindowController`: one per-app `WKWebView` status window with a compact unified
  Back/Forward/Reload toolbar and `⌘[`, `⌘]`, `⌘R`, and `⌘W` shortcuts. Loads local HTML
  directly via `loadFileURL(_:allowingReadAccessTo:)` scoped to the page's parent directory
  (no HTTP server), switches `NSApplication.shared` to `.regular` while open so the app's
  Dock icon appears and returns to `.accessory` on close, watches the file via `FileWatch` to
  auto-reload on atomic rewrites while preserving scroll position and checked CSS radio tabs,
  and shows a missing-page placeholder (`MenuWords.noPageYet`) until the file appears.
- `StandaloneMenuWindowController` and `EnvironmentValues.inStandaloneWindow`: hosts any
  tray's `MenuView` inside a regular, resizable `NSWindow` when the user reopens an
  already-running menu-bar app from Spotlight or `~/Applications`. When `inStandaloneWindow`
  is true, `menuBarWindow()` renders a scrollable standalone layout without top-anchored
  popover frame fitting or overriding `closeMenu`, so every tray control stays reachable even
  when the menu-bar icon is hidden.
- `MenuActions`: `open(_:)` routes local `.html` and `.htm` files through `MenuActions.presenter`
  (defaulting to `PageWindowController.shared`) and non-HTML files through
  `MenuActions.externalOpener` (defaulting to `LiveHostSeams.openExternal`, which calls
  `NSWorkspace.shared.open`), `quit()`, and `confirmSwitchOn(_:detail:)` (an alert naming the
  agent, its `detail` line saying what switching on starts; true on Switch on).
  `confirm(_:)` asks any `ConfirmDialog`; a destructive one is drawn so, and Return does not
  press it.
- `FileWatch` and `ProcessCommandRunner`: the live file watch and the `CommandRunner` over
  `posix_spawn`. Their process and file boundaries, and the window fit, are proven live by
  the `MenubarKitViewsSmokeTests` target, which uses throwaway scripts and folders of its
  own.
- `ProcessCommandRunner.start(_:done:)`: `run` plus a `CommandHandle` for a Stop button.
  The handle's `cancel()` kills the command's whole process group with SIGKILL, at once
  rather than at the timeout; it is idempotent, and a no-op once the run has ended on its
  own. `done` still fires exactly once. A canceled run reports
  `.exited(code: 128 + SIGKILL, ...)` with whatever output arrived, because
  `CommandOutcome` carries no cancel flag (adding one would break every app's exhaustive
  matches), so a caller reads cancellation from `handle.isCanceled`. The flag is set before
  the kill, so it already holds when `done` runs. `run` is unchanged.
- `RunLoopClock`: the live `MenubarClock`, over the system uptime and `Timer`s on the main
  run loop's common modes, so timers keep firing while the menu is open. A repeating timer
  may fire up to `toleranceShare` (a tenth) of its period late, so the system can batch
  wakeups; a one-shot timer fires with no slack, since it times something a person waits
  on. `tolerance(forInterval:repeats:)` is that rule, checked by the smoke target.
- `AlertNoticeReader`, `NotificationsPermissionWriter`, and `MenubarNotifier`: native macOS
  notification delivery over `UNUserNotificationCenter`. `AlertNoticeReader` reads a regular,
  user-owned `alert-notice.json` with `O_RDONLY | O_NOFOLLOW` under a byte cap;
  `NotificationsPermissionWriter` writes `app-notifications.json` atomically with mode `0600`
  (creating a missing parent directory `0700`). `MenubarNotifier(bundleID:)` requests
  `[.alert, .sound]` authorization on `start()`, syncs `app-notifications.json`, deduplicates
  and posts notices via `postLatestNotice()` (firing `onPosted` after delivery for one-shot
  notifier apps), presents banners while active, and routes clicks to `onOpen`. Skips
  `UNUserNotificationCenter.current()` when running outside an app bundle.
- `menuBarWindow(width:)`, and `menuBarWindow()` at `MenuStack.width`: sets `closeMenu` to
  close the menu's own window, fits that window to the content's height, keeping its top
  edge, and scrolls a menu taller than its screen.

An app MUST install `menuBarWindow()` once, on the outermost view of its window-style
menu-bar extra:

```swift
MenuBarExtra { MenuContent().menuBarWindow() } label: { ... }
```

A tray's menu, drawn in the kit's frame:

```swift
MenuStack {
  TitleRow(title: title, version: version)
  MenuSection(header: "STATUS", isEmpty: lines.isEmpty, whenEmpty: .message("None")) {
    ForEach(lines, id: \.label) { StatusRow(label: $0.label, value: $0.value) }
  }
  MenuSection(
    // prose: ignore[AGENTS] a menu section's header label, not a file
    header: "AGENTS", isEmpty: agents.isEmpty, whenEmpty: .message("None")
  ) {
    CappedRows(agents, id: \.name, light: \.light) { row in
      OpensPage(path: page) {
        HealthRow(light: row.light, name: row.name, detail: row.detail, help: nil)
      }
    }
    MoreOnPage(count: cut, path: page)
  }
  MenuGroup {
    PageAction(title: "Open status page", symbol: "doc.text.magnifyingglass", path: page)
    MenuItem(title: "Quit", symbol: "power", shortcut: "q") { MenuActions.quit() }
  }
}
```

Without it `closeMenu` does nothing, so no `MenuItem` closes the menu, and the window never
shrinks to a shorter menu.

### Fitting the screen

`MenuFit` (in `MenubarKitCore`) is the one place that says how much a menu shows, from the
usable height of the screen it is open on:

| Usable height | Rows a section shows |
| --- | --- |
| under 800 points | 3 |
| 800 to 1,100 | 5 |
| over 1,100 | 8 |

`menuBarWindow()` reads the height from the menu's own window each time it opens or changes
screens, and hands the fit down through the environment. Three things follow from it.

- **`CappedRows` folds the rest.** The worst rows by `light` show (the first ones without it),
  all in the order given, and the others open under `N more`, drawn by the same closure, so a
  folded problem keeps its Acknowledge. A lone leftover row is shown, since "1 more" would take
  its room. Where acknowledged problems stay in place, pass `quiet`, so they rank as healthy
  rows and never fold a live problem away. The split is `CappedSplit`, which a text transcript uses too.
- **An open fold scrolls** once it is taller than about a third of the screen.
- **The menu never leaves the screen.** Past the screen's height the whole menu scrolls, so
  Settings and Quit can always be reached. Each opening starts at the top.

Never cap a list in a tray's own model: a row only counted has no button to clear it by. Only
rows a file leaves out are `MoreOnPage`.

### Clearing a problem

No problem may sit in a tray with no way to clear it. Each row that can show one has a
`Problem(id:causes:light:)`, and Acknowledge keeps it quiet: out of NEEDS ATTENTION, the
count, and the dot, but still on view, with Undo.

- **It stays quiet** while every cause the row fails for now was acknowledged, at a light no
  worse, so one cause of several clearing never brings it back. **It returns** when a cause is
  added, the light gets worse, or the row recovered since. A cause that cleared and later
  returns is new again.
- **A passing extra cause leaves the known ones known.** The row shows while a cause that was
  not acknowledged is there, whatever its light, and is quiet again once only known causes are
  left at a light no worse. The same causes at a worse light, or a judged row with none of
  them, drop the acknowledgment.
- **A look that could not judge the row (`unknown`) changes nothing.** It never narrows or drops
  what is known, and it is quiet when all its causes are known, whatever light they were
  acknowledged at. It shows for a cause never acknowledged, and acknowledging that adds it to
  what was known, each cause at its own light. So a failure acknowledged before the Mac went
  offline is still quiet when it is back, and a cause acknowledged at `unknown` shows again if
  it later stands alone at `failed`. The accepted cost: a cause that clears and returns within
  one unjudged spell stays quiet, since no look could tell that it had gone.
- **A row judged from random samples passes `remembersCauses: true`.** A cause its look leaves
  out is then only unseen, so the acknowledgment never loses it for that, not even at a `good`
  light, and acknowledging finding `y` keeps finding `x` known. It still shows for any cause
  not acknowledged. The same causes at a worse light show too, and only those are forgotten.
  Undo forgets them all, and otherwise only naming the row in `healthy` does, so such a tray
  passes `absent: .unknown`. A finding that was fixed and then broke again under the same cause
  stays quiet until then. The newest 500 causes are kept, or all of the last look's when it had
  more; the ones acknowledged longest ago go first, and show again if they return.
- **`id`** names the row, the same on every read, and belongs to one row only.
- **`causes`** names each reason the row fails now, one entry apiece, never joined into one
  string; `Problem(id:cause:light:)` is for a row with one. An empty set means no cause can be
  named, and matches only an empty set. `cause` reads them back in one line, for display.
- **A cause** names one failure: a run's stamp, a bucket id, a report count, or for a
  threshold row the threshold crossed. Take it from the source where the source has one.
  Otherwise pass `Cause.steady(text)`, which strips elapsed times (`36 hours ago`, `for 3
  days`, `no answer for 1 h 10 min`) and read-at times (`As of 3:30 PM:`), and keeps dates,
  clock times, ids, counts, and exit codes. It cannot tell a count that moves by itself
  (`2,921 of 3,000`) from one that means something, and `StatusTime.text` rewords a time as
  the days pass, so a row with either needs a cause of its own.
- **`reconcile(shown:healthy:readable:absent:)`** runs after each read. `shown` is every row
  now shown, acknowledged ones too, and an entry narrows to the causes its row still has, by
  the rules above. A `good` light there is a recovery, while `off`, `waiting`, and `unknown`
  keep the entry whole. `readable: false`, for a source that is missing, malformed, or
  stale, changes nothing. `absent: .recovered` is for a list that holds
  problems only; `.unknown` is for a source that may leave a row out for another reason. A
  tray with several sources passes `.unknown`, and names in `healthy` the recovered rows of
  each source it did read.
- **`causes(of:)`** gives the causes a row is acknowledged for now, empty when there are none.
  Read them there, never from `stored`, whose form may gain keys.
- **`ProblemSplit`** splits a section's rows into `active` and `acknowledged`, and gives
  `activeProblems`, `count`, `worst`, `bar`, and `offersAcknowledgeAll`. Never work the bar
  out by hand: a tray with several sections makes the bar from one split over all their
  problems.
- **The store** keeps each entry as its list of causes, oldest acknowledged first, and its worst
  light's `storedName`, under `acknowledgedProblems` unless the tray names another key. `lights`
  holds the causes at another light, and `unnamed` the light of a row that named no cause beside
  ones that did; both are left out when there are none, and entries kept without them still
  read. Anything malformed reads as nothing acknowledged, so a problem shows again rather than
  hiding. `update` saves only a change. A test passes its own `AcknowledgmentStore`, never the
  real defaults.

A tray whose problems are a list, in its state object:

```swift
// Kept: `store` is UserDefaultsAcknowledgmentStore(defaults: .standard) in the live app.
@Published private(set) var acknowledgments: Acknowledgments  // store.load() in init

var problems: [Problem] {
  rows.map { Problem(id: $0.key, cause: $0.cause ?? Cause.steady($0.text), light: $0.light) }
}
var bar: BarState { ProblemSplit(problems, acknowledgments: acknowledgments).bar }

func didRead(fresh: Bool) {
  store.update(&acknowledgments) {
    $0.reconcile(shown: problems, readable: fresh, absent: .recovered)
  }
}
func acknowledge(_ seen: [Problem]) { store.update(&acknowledgments) { $0.acknowledge(seen) } }
func undo(_ id: String) { store.update(&acknowledgments) { $0.undo(id) } }
```

And in its menu, where `split` is the `ProblemSplit` of `rows`, and `problem(row)` the
`Problem` made above:

```swift
MenuSection(header: "NEEDS ATTENTION", isEmpty: split.active.isEmpty, whenEmpty: .hide) {
  ForEach(split.active, id: \.key) { row in
    ProblemRow(
      light: row.light, name: row.name, detail: row.text, time: row.time, path: page,
      control: .acknowledge { state.acknowledge([problem(row)]) },
      actions: [
        RowAction(title: "Run again", help: "Starts the job now.", pending: row.isRunning) {
          state.runAgain(row.key)
        }
      ])
  }
  AcknowledgeAllItem(offered: split.offersAcknowledgeAll, count: split.count) {
    state.acknowledge(split.activeProblems)
  }
}
AcknowledgedGroup(count: split.acknowledged.count) {
  ForEach(split.acknowledged, id: \.key) { row in
    ProblemRow(
      light: row.light, name: row.name, detail: row.text, time: row.time, path: page,
      control: .undo { state.undo(row.key) })
  }
}
```

A tray whose problems are HEALTH or JOBS rows has no group. It draws each row in place with
`.undo` where `acknowledgments.suppresses(problem)`, `.acknowledge` where the light
`isProblem`, else `.none`, and draws every row of the section as a `ProblemRow`.

A warden's mark is the kit's frame with the warden's own sign, which stays in that tray's
core; any other app's mark stays wholly its own.
