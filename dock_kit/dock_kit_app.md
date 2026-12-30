# dock_kit: installing the Dock app

`--mode install-app` builds the Swift package in `app/` into a regular Dock app for the
tool a manifest describes, signs it, and installs it into `~/Applications`;
`--mode uninstall-app` removes it. Both need the manifest's `app` section
([dock_kit_manifest.md](dock_kit_manifest.md)). The steps are `signed_app`'s
([signed_app.md](../signed_app/signed_app.md)); `src/dk_app_layout.py` supplies the
app's names and keys from the manifest, `src/dk_app_install.py` runs the steps, and
`src/dk_app_scratch.py` keeps the build's temporary folder and removes the cache earlier
installs left.
Only these two modes import `signed_app`, so the Quick Action and every other mode work
without it; the tool's entry script puts `signed_app`'s folder on `sys.path` beside the
kit's other libraries, as `samples/example_entry.py` does.

## What the app is called

| Name | Value |
| --- | --- |
| Bundle | `~/Applications/<app.display_name>.app` |
| Bundle id | `local.dockkit.<name>` |
| URL scheme | `<name>-dock`, the one the runner's hand-off opens |
| Executable | `dock-kit-app`, the package's product |

With an `app` section the manifest's `name` starts with a letter, so the scheme is one a
URL can carry.

The Info.plist is a regular Dock app's, with no `LSUIElement` key, and adds:

- `CFBundleIconFile`: `AppIcon`, the `.icns` drawn from `app.icon` and `app.small_icon`
  (the small drawing supplies the 32-pixel and smaller images).
- `CFBundleURLTypes`: the one scheme above.
- `CFBundleDocumentTypes`: one entry, role `Viewer`, `LSHandlerRank` `None`, whose
  `LSItemContentTypes` are the Quick Action's send types (`public.folder` for folders,
  each extension through the same table). The entry is what lets a folder dropped on the
  Dock icon reach the app; rank `None` means the app is never made the opener of
  folders or of any file type.

`dock-app.json`, in the bundle's `Resources` folder, holds what the app reads at start,
in its decoder's snake_case keys: `name`, `display_name`, `scheme`, `interpreter`, `entry` (the entry
script, resolved), `accepts` (`folders`, `extensions`) and `path`. `interpreter` is the
default role's: this interpreter, or the one `--python =<path>` names. `path` is the
installing shell's `PATH`, recorded for the jobs the app runs, since an app opened from
the Dock starts with a minimal one; as for the Quick Action, only `PATH` is recorded,
never another variable, and the key is left out when the shell's is unset or empty.
Nothing in the Swift source names a tool.

## Install, step by step

1. **Refuse** before anything is built: a manifest with no `app` section; an entry
   script in a linked git worktree (install from the repository's main checkout, since
   a linked worktree is often removed once its work is done); a missing default role
   (`""`) (only the default role is required at install time; named `{python:<role>}`
   roles are optional and fail per job at drain time if omitted); a role given that no
   command names; a given path that is not an executable file; no signing identity in the
   signing setting; and anything at the bundle's path that is not the kit's own bundle (a
   link, or a bundle whose id is another app's).
2. **Build**: in the state folder, made private, the work folders of installs no longer
   running are swept; a `.scratch` build cache an earlier install kept there is removed
   (a link there is unlinked, and what it leads to is left alone), printing
   `removed the old build cache in the state folder`; `swift build -c release` runs
   into a private folder made fresh under the system temporary folder (`TMPDIR`),
   named `<bundle id>-build-` and a random part, and removed once the bundle is signed,
   whether or not the install succeeds, so no build cache is kept anywhere; the icon is
   drawn; `dock-app.json` is written; the bundle
   is assembled in a private staging folder and signed and verified there. The
   signature carries the hardened runtime (`--options runtime`): the loader then
   ignores `DYLD_` variables such as `DYLD_INSERT_LIBRARIES` and a debugger cannot
   attach, so no other process can put code into the app that runs the tool. It needs
   no entitlement: the app loads no plug-in, uses no JIT, sends no Apple events, and
   only starts the tool's interpreter as a child process. The settings the app runs
   from are the bundle's own `dock-app.json`, sealed by that signature; the app's
   `--settings` option is honored only by a debug build run from the build folder, which
   has no such file. The install's release build never reads it, and reads the bundled
   file only once it has checked its own signature, running and on disk, sealed
   resources included, and found the file to be its signed bundle's own. It then reads
   the file once (a regular file, not a link, no larger than `SettingsTrust.maxBytes`)
   and decodes those bytes only when their SHA-256 is the one the signature seals for
   that file, and runs them only when they name that bundle
   (`app/README.md`, `SettingsTrust` and `CodeSeal`). So the bytes decoded are the bytes
   the signature seals: a `dock-app.json` renamed into the bundle between the check and
   the read is refused, and the executable copied out of its bundle, beside a
   `dock-app.json` of someone else's or wrapped in a bundle of their making, refuses to
   load rather than run what that file names. What this does not stop is someone signing
   a changed bundle again with an identity of their own: that is then their code, not
   the installed app, and carries none of the installed app's identity.
3. **Place**: the bundle is swapped into `~/Applications` in one atomic step (an
   upgrade exchanges the new bundle with the old, so the path is never empty), and
   registered with LaunchServices.
4. **Confirm**: the installed bundle must verify (`codesign --verify --strict`) and its
   Info.plist must read back its bundle id. Then, when `display_name` has changed, the
   bundle the previous `app.json` recorded is removed as uninstall removes one (below),
   since it holds the same bundle id and URL scheme and LaunchServices could hand it
   the results. It goes only when it sits directly in `~/Applications`, is not a link,
   and reads back `local.dockkit.<name>`; anything else is left where it is. A removal
   that fails exits 1 before the record, so `app.json` still names it and the next
   install tries again.
5. **Record**, each file atomically and readable by the user alone: `app.json`,
   `{"bundle": "<absolute .app path>", "scheme": "<name>-dock"}`, which the runner's
   hand-off reads ([dock_kit.md](dock_kit.md), "Handing a result to the app"), and
   `roles.json`.

A refusal exits 2 and a failed step exits 1, each one line on stderr beginning
`could not install the app:`; nothing is recorded after a failure, so the runner goes on
posting its own notifications. codesign's output never reaches a message, since it can
name the signing identity. Install prints `installed <path>` and a line asking for the
app to be opened once, so macOS asks whether it may post notifications: the permission
belongs to the bundle id, and the app records the answer in `app-notifications.json`.

With the app installed, the Quick Action opens it on the run it queued: the Quick
Action queues its items itself, then runs `open <scheme>://show/<job id>` for the first
of them, which launches the app or brings it forward on that run, and then drains as
always. `app.json` and the bundle's own bundle id decide whether the app counts as
installed, and a failed `open` is reported on stderr without stopping the run
([dock_kit.md](dock_kit.md), "Opening the app on a queued run").

## Interpreter roles

`--python` takes `<role>=<path>`, once per role. `=<path>` names the default role, the
interpreter `{python}` stands for and the app runs the entry with; without it, that is
the interpreter running `install-app`. A path is made absolute but never resolved, so a
virtual environment's interpreter stays the environment's.

`roles.json` in the state folder records the named roles (never the default one) as one
JSON object of role to absolute path. Every `drain` through the CLI, from the app or the
Quick Action, reads it and fills each `{python:<role>}` from it. A file that is a link,
over 64 KiB, not JSON, or not a role-to-absolute-path object is reported on stderr as
`ignored roles.json: <reason>` and left out, so the queue still runs and a job needing a
role fails alone, recorded and announced as
`could not run: missing interpreter (roles.json unreadable)`; with no file at all it is
`could not run: missing interpreter`.
Install rewrites it each time; uninstall leaves it.

## The Dock badge

The app's Dock badge counts the finished runs that need a look (a `look` value above 0, or
an exit that is not 0; `dock_kit.md`, History) and have not been opened in the app; at zero
there is none. Waiting and running jobs never appear in the badge.
Opening a run in the window, or from its notification, while the owner can see the window
marks it opened in `app-seen.json` in the state folder. That file's `since` is the time it
was first made, and runs that ended before it count as opened, so the first launch shows no
backlog. The window marks the same runs, through the same rule: each such Done row shows an
accent dot before its name and its name in bold until it is opened.

The window follows the queue: when the next job starts, the pane moves to it, unless the
owner clicked a row, which pins the pane. A run the pane followed while it ran or waited is
not marked opened while the drainer still holds its lock or a job still waits, so a
finished run the pane leaves this way keeps its mark. It is marked once the owner clicks it, or once
a status read finds the drainer idle with nothing waiting. Opening a finished run from its
notification, or the Quick Action's show request for one, marks it opened even while
other jobs wait.

Uninstall keeps `app-seen.json`, by choice: a reinstall soon after then badges nothing the
owner already opened. The cost is that a reinstall after a long gap may count the runs that
finished in between, since they ended after `since` and were never opened in the app.

## The pane's buttons

The pane under a selected run holds one fixed row of buttons, in one order: Show in
Finder, the run-again button when `run` gives an `again_label`, and each action other than
`run` in the manifest's order (grouped into a dropdown menu when `group` is set, with
optional `subgroup` section headers inside the menu). In `RunPane` (`RunDetail.buttonEntries`),
Stop appears only while the selected job is running and Remove appears only while it is
waiting, while `RunDetail.buttons` keeps the flat fixed-slot list with Stop and Remove
grayed when inapplicable. An action declaring `offered_on: "*"` is offered on every
finished `item` row. An action a picture names is not in the row: its button sits under
its picture instead (see Pictures, below). Each shows its SF Symbol and its label: `folder`,
the action's own `symbol` (`circle` without one), `stop.fill`, and `xmark`. Item action
buttons that do not apply to the run are grayed rather than hidden, so the row does not
shift as the selection changes, and hovering them says why. Each button keeps its full
label: when the pane is too narrow for the whole row, it wraps to a second line rather than
cutting a label off.
The reason shows about a third of a second after the pointer stops, not macOS's
usual second.

| When | The grayed button says |
| --- | --- |
| An action on a run some newer job of the item replaced | `Only on the newest run of <item>` |
| An action on a finished row of an action its `offered_on` does not list (by default, any row that is not a run, such as an undo or a sync) | `Only on a <label> run`, naming each listed action's label in button order (`Only on a Fix album or Undo art run`), with `an` for `a` before a first label starting with a vowel (`Only on an Undo art run`) |
| An action whose `offer_when` fails on this run | The `reason` of the rule's first `because` entry whose field is above its `above`, else the rule's `reason`, else `Not offered for this run` |
| An action on a finished run with no record | `This run changed nothing to act on` |
| An action on the item's newest listed run after a clear (`cleared_items`) | `Drop <item> again first`, or `Choose <again_label> first` when there is that button |
| An action on a job still waiting or running | `Available once the run finishes` |
| The run-again button on a global action's row | `Global actions have no item to run again` |
| Stop on a job that is not running | `Nothing running to stop` |
| Remove on a job that is not waiting | `Only a waiting job can be removed` |

`<item>` is the item's folder or file name, as a confirmation's `{item_name}` reads. Each
`<label>` is an action's `label`, so with the default `offered_on` the reason names the `run`
action's (a `run` labeled `Find lyrics` reads `Only on a Find lyrics run`). When more than one holds, the
first that holds wins, except that a waiting or running job's actions say `Available once
the run finishes` unless a newer job of the item exists, which says `Only on the newest run
of <item>`. An offer rule is read only on a row the action is offered on, since it reads
that row's values. The enabled buttons are exactly those the pane offered before the row was
fixed, less the actions drawn under pictures and any `global` actions (which sit in the
window's toolbar instead of the per-run row), and the run-again button; a confirmation or a time bound applies only
to an enabled one. On a global action's own row, Show in Finder is grayed as
`Global actions have no file in Finder`. Notifications still carry only the actions a run offers.

The run-again button (`arrow.clockwise`, or `run`'s own `symbol`) queues `run` on the item
just as dropping it does, and like a drop it opens Settings instead while a tool setting fails
its check. It needs only the item's newest finished row: unlike the other actions, it does not
care which action that was, whether it left a record, or whether the item was cleared. An older
row's says `Only on the newest run of <item>`, and an unfinished job's `Available once the run
finishes`. Notifications do not carry it.

**Moving between runs.** The pane changes to another run in one step, once that run's record and
pictures are read (`PaneSwap`): until then it shows the last run whole, and its buttons ignore
presses, so none acts on the run just left. They are not grayed for that moment, which would
be a flicker of its own. A run still not read after a second is shown with what it has, its
pictures following. The images runs recorded are kept in memory, the 64 used last, each until
its file changes, so going back to a run shows them at once.

The Done list sets its rows apart with a thin full-width line between them and a little
more room above and below each, with the selection highlight covering the row.

## Pictures

An action may declare `pictures` (`dock_kit_manifest.md`): images the pane shows beside the
item's current cover on that action's finished rows, each with another action's button
under it, such as a choice of new covers each with the button that applies it. On such a
row, a strip of pictures sits between the title and the track table:

- `Current` first: the item's cover, found by the manifest's `cover` rules as the cover
  beside a running run is, or `No cover` when the manifest names none or none is found.
- Then each picture whose action the row offers and one of whose `files` exists in the item,
  in the manifest's order, the first existing file of each shown.
- Each at 160 points, its label above it and, below it, its pixel size from the file's header
  and its byte size (`1400 × 1400 · 412 KB`), or `unreadable` when it cannot be read.
- Under each picture but `Current`, its action's button, drawn as a fixed-row button is:
  grayed with its reason when it does not apply, and asking its confirmation first when it
  has one.

The strip is not drawn when no picture's file exists, and a row offers a picture's action
only while it is its item's newest, so an older row never shows a picture already used or
replaced. The strip scrolls sideways when the pane is too narrow for it.

Each picture is read as the cover is: a regular file, with no link anywhere along its path
below the item, inside the item, at most 20 MiB, and declaring a raster of at most 100
megapixels in its header; it is decoded as a thumbnail of at most 512 pixels, never whole.
The covers and pictures read are kept until a job of their item finishes, and read again
then, so after an action replaced the cover, `Current` shows the new one.

## What a manifest opts into

Four more parts of the window are off until a manifest names them (each key's rules are in
`dock_kit_manifest.md`):

- `app.cover`'s `row_thumbnail`, `show_on_finished` and `show_squareness`: the cover in the
  Done list and on finished runs, and how far off square an image is in its caption.
- `media`, the manifest's or an action's own: the images a run started from and left,
  or the one image it left as it was, under `unchanged_label`.
- `tracks.changes` and `tracks.run_notes`: what a run changed in each track, and in the
  item as a whole.
- An action's `callouts`: a line for each thing a run left to review.

The status document leaves out every one of these a manifest does not declare, so a tool
that opts into none keeps its window as it is, and an app built before a key existed
ignores it. All of them are read from the item and its run record, and none writes there.

## Old runs leave the Done list

A run is checked when its Done row shows no mark: a run that needs a look once
it is opened (or ended before the seen file's `since`), and a clean run whether or not the
pane ever showed it, since a clean run never carries a mark. The one exception is a run the
pane followed while it ran, while the drainer holds its lock or a job waits: the app holds
that run unmarked (`QueueFollow.holdsMark`), since the queue may still move the
pane on and leave it unchecked, so it is not checked yet either.

A `Clear Checked` button at the Done heading removes every checked run, each item's newest
run included, after one confirmation: `Clear N checked runs?`, and, when an item's newest
run is among them and offers actions, which items lose which actions until they are
dropped again. Individual finished rows can also be cleared one at a time via per-row
clear, which invokes `forget` for that single `job_id` (asking confirmation if it is the
item's newest run with offered actions). Checked runs older than a set number of days are
removed by themselves, newest runs included, without asking: after the first status read,
once a day while the app runs, and whenever the setting changes. That age-out runs in the
background, so a quiet success leaves the status line as it was; only its failure is
reported there. A marked run stays until it is checked.

**Session history (`SessionHistory`).** At launch, finished rows that already existed in
`history.jsonl` are hidden behind a footer toggle (`Show earlier history`) so the Done
list starts clean for the current session; running jobs, waiting jobs, and runs finished
during the session always appear, and toggling the footer reveals or hides the pre-launch
rows without deleting anything from disk.

An item's actions (Undo, Sync timing) act on its newest saved run, not on the row, so once
its newest run is removed, its older rows offer nothing until it is dropped again.
The kit records this, so every surface agrees: `forget` writes a cleared line for the
item, the status lists it under `cleared_items`, and the window, its notifications'
buttons, and the confirmation all read the item as having no newest finished run. The
item's next run supersedes the line.

The age-out is a setting, in the standard Settings window (the app menu's Settings item, or
Command-comma): a switch, `Remove checked runs automatically`, on by default, and the
number of days, 30 by default (1 through 3650). The days field takes effect only on Return,
when it loses focus, or when the window closes, never per keystroke, so typing 30 never
passes through 3 and removes every run older than three days; each stepper click takes
effect at once. The app keeps both in `app-settings.json` in the state folder, beside
`app-seen.json`, written at each change; a missing or unreadable file gives the defaults.

The app decides which runs go, since it alone knows which are checked, and the kit removes
them: `--mode forget` with one `--job` per run, under the history lock (`dock_kit.md`,
"Queue and history"). Only the history line goes. The run's own record in its item stays.
`app-seen.json` keeps an opened run's id while the history file may still hold it: it drops
the ids the status does not list only when the status lists the whole file
(`history_total`), since the window reads 200 rows, and an opened run past them comes back
into view, still opened, once newer runs are cleared. It keeps a bounded number of such
ids (`Seen.maxUnlistedJobs`), the oldest dropped first, so the file never nears its cap;
a dropped run that comes back into view shows its mark again. A seen file that is there
but cannot be read (over the cap, damaged, or no regular file) counts no run opened rather
than every run, and is written afresh: every unread run then shows its mark and stays
until it is opened, never removed as checked. Only a missing file starts from now.

## The tool's settings

A manifest that declares `settings` (`dock_kit_manifest.md`, "Settings") gets them in
the same Settings window, below the age-out, one section per group in the order its first
entry appears (`SettingCheck.groups`). Each group is a disclosure group, open at first
unless `collapsed_groups` names it, with a control per entry in declaration order:

| Kind | Control |
| --- | --- |
| `switch` | A switch; on stores `true`, off `false` |
| `choice` | A menu whose first row, `Default`, blanks the value, then each choice |
| `number` | A field; text that reads as a number is stored as one |
| `text` | A one-line field |
| `folder` | A field beside a `Choose…` button, which opens a folder-only panel |
| `file` | A field beside a `Choose…` button, which opens a file-only panel |

A blank field shows its `default_hint` in gray, as a prompt and never as a value. Each
group ends in a Reset button that blanks every value of the group and saves at once.

Each value is checked as it is typed, with the reasons the kit's drainer gives before each
job (`SettingCheck.reason`); a `folder` must exist as a directory and a `file` must exist
as a regular file (or symlink to one). A value
that fails shows its label and reason in red under its control (`Work folder is
required`). A text, number, folder, or file field is written only on Return, when it loses
focus, or when the window closes, as the days field is, and only when its value passes,
so typing 250 into a field bounded at 100 never stores 2 or 25 on the way; a refused value
is not written, and the file keeps the last good value. A switch, a menu, and a folder or
file chosen with `Choose…` are written at once. A stored value that fails, written by hand,
shows its reason the same way, and a menu keeps a row for a stored word its manifest no
longer lists.

While any stored value fails that same check, the main window says so above its drop
area, naming the first such setting in declaration order with the form's own line, then
what to do (`Work folder is required. Set it in Settings before dropping.`), beside an
`Open Settings…` button (`SettingNotice`). The notice updates as values change in the
Settings window. A drop made in the app meanwhile, on the drop area, on the Dock icon, or
through the Choose button, queues nothing: the Settings window opens instead, at that
setting's group, opened, with its field focused when it is a field. A drop that arrives
before the main window has first appeared puts the notice on the status line, and Settings
opens once the window appears. A row's own action and
a queue command from outside the app (the Quick Action, the command line) are not held
here; the drainer refuses their jobs as before. An app declaring no settings never shows
the notice.

The values live in `tool-settings.json` in the state folder, beside `app-settings.json`,
never in the sealed `dock-app.json`. The app reads the file with the first status read
and writes it whole at each change, atomically and private (mode 0600, in a 0700 folder),
with only the keys the manifest declares: a key no setting declares, left from an older
manifest, is dropped on the next write. An app declaring no settings never reads or writes
the file, and its Settings window is drawn as before.

A row whose action keeps its record under a `folder` setting (`record.under_setting`)
carries a `record_base`, and the app reads its record under that folder rather than its
item: `RunDetail.recordFolder` is the base when the row has one, else the item, and the
record must stay inside it once every link is resolved.

What `DockCore` holds for this, each tested there:

| Type | Job |
| --- | --- |
| `SettingSpec`, `SettingKind` | One declared setting as `dock-app.json` carries it: `key`, `label`, `group`, `kind` (`switch`, `choice`, `number`, `folder`, `file`, `text`), and the optional `choices`, `min`, `max`, `integer`, `pattern`, `default_hint`, and `required`. Its `args` are the kit's, so the app does not read them. |
| `AppSettings.toolSettings`, `AppSettings.collapsedGroups` | The manifest's `settings` and `collapsed_groups`, each empty when it declares none. |
| `SettingValue` | A stored value: `on` (a switch), `number`, or `text` (a choice, a folder, or a text value). A whole number is written as a JSON integer. |
| `ToolSettingsFile`, `ToolSettingsRead`, `ToolSettingsWriteError` | The file's name, its 64 KiB cap, `load` (returning `ToolSettingsRead`: `.loaded([:])` for absent, `.loaded(values)` for valid, `.unreadable` for oversized or misshapen), `read` (no values for a missing, oversized, or misshapen file; a null value is blank), `data` (`{"schema": 1, "values": {...}}`, keys sorted, ASCII only, a newline at the end), `checkedData` (enforcing the 64 KiB cap and throwing `ToolSettingsWriteError.tooLarge`), `known` (only the declared keys), `path(stateDir:)`, and `backupFileName` (sibling backup name when moving an unreadable file aside). |
| `SettingCheck` | `reason`, the kit's reasons word for word, held to them by the shared `setting-checks.json` fixture; `missingFolderReason`, the one reason the live layer adds; and `groups`. |
| `SettingForm` | The form, field by field: the value a field's text stands for (`value(fromText:kind:)`; a number field's text is a number only when it is plain decimal text, so `0x10`, `inf`, and `nan` stay text and read as no number), the text a stored value shows as (`text(of:)`), a switch's and a menu's selection (`isOn`, `choice`, `value(ofChoice:)`, the `Default` row being `defaultChoice`, and `staleChoice`, a stored word the menu no longer lists), why a typed value is not saved (`reason`, which asks the live layer whether a folder exists only once the kit's check passes), the values a change or a Reset leaves (`changed`, `reset`, both keeping only declared keys), a chosen folder's text (`folderText`), and the groups open at first (`expandedGroups`). The same check reads a stored value (`reason(_:value:folderExists:)`), and `line` is the red line under a field. |
| `SettingNotice` | The main window's notice: `make`, the first declared setting whose stored value fails `SettingForm.reason`, its `key` and its `text` (the form's line, a period added unless it ends with one, then `advice`), or nil when all pass; and `buttonTitle`. |
| `RunDetail.recordFolder` | The folder a row's record is read under: its `record_base`, else its item; nil without a record. |

## Secrets

A manifest that declares `secrets` (`dock_kit_manifest.md`, "Secrets") gets a `Secrets`
section in the Settings window showing each secret's label, optional help text, and
`Configured` / `Missing` status, with `Set…` / `Update…` (opening a native `SecureField`
sheet) and `Clear` buttons. Secret values are never logged or kept in `StatusModel`: the
app writes each target atomically at mode `0600` (creating missing parent directories at
`0700`), preserves unrelated keys and comments in `env` and `toml_key` files, and refuses
symlink targets.

What `DockCore` holds for secrets and global actions, each tested there:

| Type | Job |
| --- | --- |
| `SecretSpec`, `SecretFormat`, `SecretTarget` | The manifest's `secrets` declarations baked into `dock-app.json` (`AppSettings.secrets`), and safe `~/...` target path resolution refusing traversal, NULs, and paths outside `~/`. |
| `SecretCodec`, `SecretWriteError` | Pure status detection (`isConfigured`), input validation (`validateValue`), and atomic content rendering (`renderUpdate`, `renderRemoval`) for `raw`, `env`, and `toml_key` formats without ever embedding secret values in errors. |
| `ActionScope`, `StatusDocument.globalActions`, `Commands.enqueueGlobal`, `Intent.globalAction` | Global actions (`scope: "global"`), rendered as clickable toolbar buttons in `MainWindow` and queued through `--mode enqueue-and-drain --action <name>` without `--items`. |

## Uninstall

`uninstall-app` removes the bundle only when its Info.plist names `local.dockkit.<name>`:
it unregisters it from LaunchServices, moves it into the state folder in one step, and
deletes it there (a delete that fails is a warning, and the next install's sweep removes
what is left). It then removes `app.json` and `app-notifications.json`, so the runner
posts its own notifications again, and keeps the queue, the history, `roles.json`,
`app-seen.json` (the runs opened in the app, which its Dock badge leaves out), and
`app-settings.json` (the Settings window's choices), and `tool-settings.json` (the tool's
settings), so a reinstall keeps them. A
link or another app's bundle at the path is refused, exit 2, and nothing is removed.
The bundle `app.json` recorded goes too when it is the app under an earlier
`display_name`, on the same three conditions install uses. Uninstall prints
`removed <path>` for each bundle removed; with none it prints `no app installed` and
still removes the two files.

## Tests

The suites run against `signed_app`'s scripted host (`tests/_dk_app_fixtures.py`):
swift, codesign, git, lsregister, Inkscape, sips and iconutil are fakes, and the home,
its `Applications` folder and the state folder are temporary, so no test builds, signs,
registers or touches the real home. The build-folder suite hands `install_app` a
temporary folder of its own as the build's root, so it can check the folder is gone.
The sample manifest's `app` section and its two
drawings in `samples/icon/` are what they install. A real install runs only by hand,
from the main checkout.
