# dock_kit

A kit that lets a command-line tool be run from a Finder Quick Action. The kit names no
tool: everything tool-specific comes from one JSON file the tool ships, its **manifest**,
which is the kit's only tool-specific input. Change the manifest, never the kit, to serve
another tool.

A tool ships its manifest and a thin entry script that calls `dock_kit.main`; the Quick
Action the kit installs runs that script on whatever is dropped, and the kit queues each
item, runs the tool's command on it, records the result and posts one notification.

## Layout

- `dock_kit.py` is the CLI a tool's entry script calls (`main`): the parser, the checks
  between options, and the dispatch. Importing it puts `src/` on `sys.path`.
- `src/dk_cli_modes.py` holds each mode's work.
- `src/dk_status.py` builds the status document the Dock app reads.
- `src/dk_manifest.py` loads and validates a manifest, builds a run's argv and renders its
  summary.
- `src/dk_actions.py` parses the manifest's named actions (or maps Phase 1's top-level
  command keys to them); `src/dk_argv.py` builds an action's argv from its command,
  interpreter roles and settings parts included.
- `src/dk_settings_spec.py` parses a manifest's declared tool settings and
  `collapsed_groups`; `src/dk_settings_values.py` reads and writes their stored values
  (`tool-settings.json`), checks each value, and turns them into argv parts.
- `src/dk_secrets_spec.py` parses a manifest's declared `secrets` (`raw`, `env`, `toml_key`)
  and validates their `~/...` targets.
- `src/dk_action_button.py` parses `symbol`, `again_label`, `pick_file`, `confirm`,
  `group`, and `group_symbol`, how an action looks and collects input.
- `src/dk_action_offers.py` parses `offered_on` and `offer_when.because`, and checks the
  rules that tie one action to another once every action is parsed.
- `src/dk_view_spec.py` parses the `app`, `record` and `tracks` sections the Dock app
  reads, and an action's `pictures`; `src/dk_media_callouts.py` parses `media` and `callouts`.
- `src/dk_manifest_fields.py` holds the validators the parsers share, `ManifestError`,
  `SummarySpec`, and the kit's one cut rule, `cut_to_limit`, which the notifications and
  `running.json` share; `dk_manifest` re-exports `ManifestError` and `SummarySpec`.
- `src/dk_spool.py` is the spool queue: enqueue, list, claim and finish jobs.
- `src/dk_accepts.py` parses the manifest's `accepts`.
- `src/dk_enqueue.py` queues a drop: it checks each item, expands each folder, and asks
  about a large drop. `src/dk_expand.py` expands a dropped folder into what it queues, and
  `src/dk_ask.py` shows the question.
- `src/dk_history.py` appends and reads the run history.
- `src/dk_notify.py` posts one macOS notification via `osascript` for runner-level errors
  that have no job id (refused drops, unconfirmed large drops, and a stopped queue).
- `src/dk_handoff.py` hands each finished or stranded job to the installed Dock app when
  the app is allowed to post notifications, and stays silent otherwise (never falling back
  to `osascript`).
- `src/dk_app_open.py` opens the installed Dock app on the first job the Quick Action
  queued (`--via-app`).
- `src/dk_quick_action.py` builds, installs and removes the Finder Quick Action.
- `src/dk_quick_action_icon.py` gives the installed Quick Action the app's icon as its
  Finder icon.
- `src/dk_quick_action_setup.py` draws the Quick Action's menu image and asks macOS to
  refresh its Services after install-quick-action.
- `src/dk_drain.py` is the drainer: it runs each queued item under the drain lock;
  `src/dk_drain_reasons.py` words why a job failed or was refused and writes a run's
  stderr through to the kit's own, and `dk_drain` re-exports its three functions;
  `src/dk_drain_settings.py` checks a job's stored settings and gives its `{settings}`
  parts and record base, or the reason it may not run.
- `src/dk_stream.py` runs one item's command with its stdout streamed, and
  `src/dk_running.py` keeps `running.json` and the stop request.
- `src/dk_stop.py` stops the running job.
- `src/dk_app_layout.py` derives the Dock app's names, Info.plist keys and baked
  settings from the manifest; `src/dk_app_install.py` builds, signs, installs and
  removes it through `signed_app`; `src/dk_app_scratch.py` gives the build a private
  folder under `TMPDIR` and removes an old build cache; `src/dk_roles.py` keeps the interpreter roles
  install records. See [dock_kit_app.md](dock_kit_app.md).
- `src/dk_page_bridge.py` (with `src/dk_page_actions.py` and `src/dk_page_views.py`) is the
  Windows `PageApp` backend CLI bridge (`python -I`, `O_BINARY` bounded request reads,
  schema-1 JSON replies); see [src/dk_page_bridge.md](src/dk_page_bridge.md).
- `src/dk_cover.py` parses PNG/JPEG/WebP header dimensions with the standard library and
  loads bounded, non-symlink cover art and picture previews as base64 `data:` URLs (sidecar
  files first, optional embedded audio art via `mutagen`).
- `test_dock_kit.py` runs the grouped suites in `tests/`.
- `app/` is the macOS Dock app's Swift package; its `README.md` says what each part does.
- `web/` is the Windows Dock app's generic manifest-driven Web UI (`web/index.html`,
  `web/css/dock.css`, ES modules under `web/js/`, and `node --test` suites under `web/tests/`).

## Manifest

The manifest's format is in [dock_kit_manifest.md](dock_kit_manifest.md).

## Queue and history

Each tool gets one state folder, `~/Library/Application Support/<name>-dock`, where
`<name>` is the manifest's `name`. The folder and every folder in it are mode `0o700`,
set explicitly so the umask cannot loosen them:

| Entry | Holds |
| --- | --- |
| `pending/` | One job file per item waiting to run. |
| `running/` | The job being run, moved here when the drainer claims it. |
| `rejected/` | Any file in `pending/` that failed to read or parse as a job, moved aside. |
| `history.jsonl` | One JSON line per finished item. |
| `drain.lock` | The drain lock (mode `0o600`): whoever holds it is the one drainer. |
| `history.lock` | The history lock (mode `0o600`): held for one append or one `forget` rewrite of `history.jsonl`. |
| `running.json` | While a job runs: the job, its process group and its progress (see "Running and progress" in [dock_kit_drainer.md](dock_kit_drainer.md)). |
| `stop-request` | The id of a job a Stop asked to end, until the drainer records it (see "Stop" in [dock_kit_drainer.md](dock_kit_drainer.md)). |

**Jobs.** A job id is the enqueue time in nanoseconds, zero-padded to 20 digits, a hyphen,
and 8 random hex digits (`00000001765180000000-3fa2c91e`), so ids sort as text in arrival
order and two drops in the same nanosecond cannot collide. Within one drop the ids
strictly increase even when the clock does not move. A job file is `<id>.json`, mode
`0o600`, holding `{"item": "<absolute path>", "action": "<action name>"}` and nothing
else; the item is resolved when it is queued, and `enqueue` takes the action as its
`action` keyword (`run` by default). A file written before jobs named an action holds the
item alone and lists as `run`. An action name is limited to the manifest's action-name
rule (`[a-z][a-z0-9-]{0,31}`, matched whole): an `action` that is not a string, or a
string outside that rule, sends the file to `rejected/`, and `enqueue` refuses it with
`ValueError` before writing. A valid name the manifest does not declare is that job's
refused record (exit `-3`, summary `refused: no action <name>`), never a crash, and the
queue goes on. `enqueue` refuses, before writing, a job that would pass the 64 KiB cap.
Each file is created whole (a hard link from a finished staging file), so a reader
never sees half of one; hidden names, which is what a staging file has, are ignored.

**What a drop queues.** Each dropped item the tool takes is one job, a folder included.
With `accepts.expand` set, a dropped folder is a container instead, and queues one job for
each thing inside that the mode names:

| `expand` | A dropped folder queues |
| --- | --- |
| `files` | Each regular file directly inside whose lowercased name ends with an accepted extension, sorted by name; subfolders are skipped. |
| `files-recursive` | The same files at any depth, sorted by path. A folder holding one of the manifest's `skip_folders_holding` names is passed over whole. |
| `albums` | Each music album the folder stands for, in the finder's order (see "Albums" below). |

Every mode skips hidden names and never enters a linked folder; a symlink to a file
counts only when it leads to a regular file. A dropped file is still one job, the jobs
keep the drop's order, and a file named twice (dropped beside its folder, or linked to)
is queued once. The `queued` line counts the jobs, not the dropped items.

Only `run`, which is what a drop runs, expands. Any other action is offered on a finished
row, whose item is already one job, so its folder is queued as it is: expanding it again
could undo something other than that row.

- **Nothing inside.** The folder queues nothing and is not refused: stderr says
  `nothing to queue in <folder>: no <extensions> file inside` (`directly inside` for
  `files`, and `no album inside` for `albums`), and one notification, titled by the
  folder's name, says so too.
- **A folder that cannot be listed.** The dropped folder itself is refused with the
  system's reason, as an unreadable item is. One inside it is passed over: stderr names it,
  and one notification counts them.
- **Too much.** A folder holding more than `MAX_EXPAND_ITEMS` jobs (`src/dk_expand.py`) is
  refused.

**Asking about a large drop.** When dropped folders bring more than `ASK_ABOVE` jobs
(`src/dk_enqueue.py`), the kit asks first, in a macOS dialog, since a drop has no
terminal: `Queue 1,200 albums from Albums?`. Only a click on **Queue** queues them.
Cancel, the Return key, no answer in five minutes, and a dialog that cannot be shown
each queue nothing of the drop, count every dropped item as refused, post one
notification, and exit `1`. `--yes` skips the question. Files dropped by themselves were
chosen one by one, so they never raise it, however many.

**Albums.** The kit knows no music. A tool whose manifest says `albums` hands
`dock_kit.main` an `albums` finder (`AlbumFinder` in `src/dk_expand.py`), which is
called with the dropped folder, the manifest's `album_extensions`, and the folder its
`library_setting` holds, or None while that is unset. Without a finder such a drop exits
`2`, and so that no folder is split against the wrong library, a settings file that does
not read refuses it.

**Draining.** The drainer lists `pending/` oldest first, moves a job to `running/` before
running it, and removes the file when the run is over. A job is in `running/` only while
a drainer runs it, so one found there by a drainer that has just taken the drain lock was
stranded: its drainer was stopped before the run finished. `stranded()` lists those, for
that drainer alone (see "Stranded jobs" in [dock_kit_drainer.md](dock_kit_drainer.md)); nothing ever moves one back
to `pending/`. A file in `pending/` or `running/` that is
not a job (a bad name, bad JSON, a relative item, over 64 KiB, or anything but a regular
file: a link, a folder, a pipe) is read (at most 64 KiB of it, and only from the regular
file its own name names, through `atomic_write.read_bytes_nofollow`, so a pipe is never
opened and cannot block the drainer while it holds the drain lock), refused, and moved to
`rejected/` under its name plus a random suffix, so an earlier
reject of the same name is never overwritten; the rest of the queue still runs. An entry
that vanishes while the listing runs is skipped, not an error.

**Who may list.** `pending()` and `stranded()` read, reject and set modes, so it is the lock
holder's call only. Every caller without the drain lock (a re-check after releasing it, a
status report beside a running drainer) uses `pending_names()`, which lists the visible
`*.json` names in `pending/` in arrival order and reads, moves and changes nothing; a
missing `pending/` gives an empty list.

**Partial enqueue.** Enqueueing is not all-or-nothing: if it fails partway, the jobs
already written stay queued.

**Removing a waiting job.** `remove_waiting(state, job_id)` deletes `pending/<id>.json`
and returns whether it did. It returns `False` when the job is not waiting (claimed into
`running/`, finished, or never queued) and never touches a claimed job. An id that does
not match `JOB_ID_PATTERN` raises `ValueError` before the disk is touched, so no name can
reach outside `pending/`. It takes no lock: the drainer claims a job by moving the same
file from `pending/` to `running/` (`claim_waiting`), so exactly one of the unlink and
the claim finds it. A job removed after the drainer listed it fails its claim and is
skipped, with no record and no notification, and the queue goes on. Holding the drain
lock instead would turn away a drainer that tried it meanwhile, stranding a job queued
just then, and since waiting jobs exist only while a drainer holds the lock, a remove
would nearly always find it busy.

**History.** Each record holds the job id, the item, the exit code, the one-line summary,
the start and end times in ISO UTC, and four later fields:

| Field | Holds | Default when absent |
| --- | --- | --- |
| `action` | The manifest action the job ran (`run`, `undo`, ...) | `run` |
| `values` | The named groups and sums the summary was filled from, as strings | `{}` |
| `record` | The run's own record file, relative to the item | `null` |
| `record_base` | The real path of the `folder` setting `record` is relative to instead, when the action's record rule names `under_setting`; written only when set | `null` |

**`values["look"]` is the Dock app's contract.** The app counts a finished run as needing a
look when `values["look"]` reads as an integer above 0, or when its exit code is not 0; a
run with no `look` value counts only when it failed. The finished runs that need a look
and have not been opened in the app make up its Dock badge; waiting and running jobs never
badge. A tool
fills `look` by naming a summary group or a `sums` entry `look` (`dock_kit_manifest.md`,
Summary), such as the sample manifest's sum of its `skipped` and `errors` groups. The key is
`Seen.lookKey` in the app's `DockCore`.

A line written before these fields existed reads with their defaults. A `record` that is
not a relative path inside the item's folder (absolute, starting with `/`, holding a
`..` part, empty, or holding a NUL) is dropped as `null` on reading, and the rest of the
record is kept: the path is only a pointer the window may follow. A `record_base` that is
not an absolute path string is dropped with the `record` beside it, since that path read
against the item would name another file; one with no `record` beside it is dropped too. That rule is a lexical
check of the text alone: a symlink inside the item can still point outside it, so a
reader must open the file safely rather than trust the path. A wrongly typed `action` or
`values`, or any other key, makes the line not a record. Only the drainer appends, while
holding the drain lock, and only `forget` removes lines. The drainer holds the drain lock
for a whole run, so `forget` could not take it without waiting out the queue; the history
lock, `history.lock`, guards the file alone instead. An append takes it for its one
write, and `forget(state, job_ids)` for its read, filter, and replace, so no append can
land between the two and be lost. Each waits up to ten seconds for it, polling, and then
fails with an `OSError` (a failed append stops the queue, as any failed append does).
`forget` keeps every other line byte for byte, one that is not a record included,
replaces the file atomically at mode `0o600`, only when a record goes, and leaves a missing
history missing; an id it does not hold is ignored. Each record is one append-mode write
of one whole line, so a crash can tear at most the last line. The file
is held at mode `0o600`, reset on every append in case an older copy was looser. It must
be a regular file: the append opens it with `O_NOFOLLOW | O_NONBLOCK` and checks the
descriptor, and the status and `forget` read it through `atomic_write.read_bytes_nofollow`
(at most `MAX_HISTORY_BYTES`, 256 MiB, about a million runs), so a link or a pipe named
`history.jsonl` fails each with an `OSError`, never followed to another file and never
waited on while the drainer holds the drain lock. A history past `MAX_HISTORY_BYTES` makes
the status and `forget` refuse it, and nothing trims it: recover by hand, moving
`history.jsonl` aside so the next run starts a new one. A reader
skips any line that is not a record, a torn last line included, and counts the lines it
skipped rather than failing. A line whose `job_id` breaks the spool's job id rule is not a
record either: the app hands every id it lists back to `forget`, which refuses the whole
batch for one malformed id, so such an id would make Clear Checked and the age-out fail
every time.
The newest records come back oldest first.

One line that is not a record is the kit's own, and no reader counts it as skipped: the
cleared line, `{"cleared_newest": "<item>"}`. An item's actions, an undo
among them, act on the item's newest saved run, not on the row they are offered on. So
when `forget` removes an item's newest run while an older run of it stays, it writes a
cleared line for the item, and the status lists the item under `cleared_items`; the app
then offers no action on any of its rows until it is run again. A later record of the item
supersedes the line. `forget` writes the cleared lines afresh on each rewrite, each before
a torn last line, so the next append lands after it: one per item still cleared, and none
for an item superseded since or with no record left. A record left last with no newline
after it is no torn line: the cleared lines follow it, and the file ends with a newline.
An append to a file whose last line has no newline writes one first, so the new record
always starts its own line. `read_history` gives the items still
cleared, in the order their lines stand, and `total`, the count of every record the file
holds, both read from the whole file, past `--rows`.

**Global-action records (`<state>/records/`).** A global action may print a single-line
`dock-record: <json>` schema-1 record on stdout. When the action has no explicit
`action.record`, the drainer validates that JSON and writes it atomically at mode `0600`
to `<state>/records/<job_id>.json` (setting `record` to `"records/<job_id>.json"` and
`record_base` to the resolved state directory). If appending to `history.jsonl` fails, the
saved file is cleaned up; `forget` deletes `<state>/records/<job_id>.json` when its
history row is removed.

## Notifications

One macOS notification is posted per finished item: its title is the item folder's name,
passed in by the caller, and its message is the item's one-line summary. Nothing in the
kit puts a file path in a notification, since a full path names the home folder.

The notification goes through `/usr/bin/osascript`, with the title and message handed to
AppleScript as argv items after `--`, never pasted into the script text, so a quote, a
backslash or a leading dash in a folder's name cannot change what runs. Each field has
its control characters (line breaks, escapes, NUL) and any lone surrogate stripped, then
is cut to its cap, ending in an ellipsis when cut:

| Field | Cap (characters) |
| --- | --- |
| Title | 64 |
| Message | 200 |

`osascript` runs under a 10-second timeout that kills its process tree. Posting never
raises: a nonzero exit, a missing program or a timeout returns `False`, so a failed
notification cannot stop the queue. Phase 1 notifications carry no click action.

### Handing a result to the app

When the Dock app is installed and may post notifications, the drainer hands it each
finished or stranded job so the app's notification can open the run. Two files in the
state folder decide it:

| File | Written by | Holds |
| --- | --- | --- |
| `app.json` | `install-app` | `{"bundle": "<absolute .app path>", "scheme": "<name>-dock"}` |
| `app-notifications.json` | the app | `{"allowed": true}` once macOS lets it post, `false` when not |

The hand-off runs `/usr/bin/open -g <scheme>://finished/<job id>` as an argv list, never
through a shell; `-g` leaves the app in the background. It goes through the same runner
as `osascript`, under the same 10-second timeout. Only the scheme and the job id reach
the URL: the scheme must be an ASCII letter followed by up to 71 ASCII letters, digits,
and hyphens, and the job id must match the spool's job id rule, so nothing from the
item's name or path is ever in it.

The drainer stays silent (`none`) and never falls back to `osascript` whenever the
hand-off cannot happen or fails:

- `app.json` or `app-notifications.json` is missing, a link, over 64 KiB, not UTF-8 JSON,
  or not an object;
- the app does not count as installed by the same check the Quick Action makes before
  opening it (`dk_app_open.installed_scheme`, below): `app.json`'s `scheme` must be the
  manifest's own, `<name>-dock`, and its `bundle` an absolute path to an existing folder
  whose name ends in `.app`, not a link, whose Info.plist names the manifest's own bundle
  id, `local.dockkit.<name>`; so a planted `app.json` naming another scheme, `https`
  among them, never sends a result elsewhere;
- the manifest has no `app` section;
- `allowed` is anything but `true` (`1` and `"true"` do not count);
- `open` exits nonzero, cannot start, or times out.

Extra keys in either file are ignored. A failure is never raised, so the queue goes on;
the item goes unannounced and keeps its history record.
Finished jobs and stranded jobs both hand off, each under its own job id. Items refused
when queued and a stopped queue have no job id, so they stay on the runner's own
notification.

**Opening the app on a queued run.** With `--via-app`, which the Quick Action passes,
`enqueue-and-drain` queues every item first, exactly as without it, and then, when at
least one job was queued, runs `/usr/bin/open <scheme>://show/<first job id>` without
`-g`, so the app launches or comes forward on that run; then it drains as always. The
app counts as installed only when `app.json` records the manifest's own scheme and an
absolute `.app` folder, not a link, whose Info.plist names the manifest's own bundle id,
`local.dockkit.<name>`. Without it nothing is opened and nothing is said. The URL holds
only the scheme and the job id, checked as above; `open` runs through the same runner
under the same 10-second timeout. When it exits nonzero, cannot start, or times out, the
reason goes to stderr as `could not open the app on '<job id>': <reason>`, and the drain
goes on: the item is queued already, so the run never depends on the app.

## Quick Action

`dk_quick_action` builds a tool's Finder Quick Action from its manifest and installs it at
`~/Library/Services/<action_title>.workflow`. A title holding a slash or a control character
is refused, since it would not name one file. The bundle holds two files, and a third
when the manifest names a menu icon (below):

- `Contents/Info.plist` registers one service titled `action_title`, offered in Finder <!-- claim-check: ignore -->
  only, for the types the manifest accepts. The service entry names an icon,
  `NSIconName` set to `NSActionTemplate` (or the drawn menu image's name, below), and
  `NSBackgroundColorName` set to
  `background`: a service entry with no icon name is listed only under the right-click
  Services submenu, and one with these two is a Finder Quick Action. Its types are `public.folder` when it takes folders, then one
  type per extension. Extensions map through a small explicit table, `EXTENSION_UTIS`
  (`.mp3` is `public.mp3`), and one the table does not know falls back to `public.data`,
  which offers the action for any file, so an item the tool does not take must be told
  apart after the drop. The standard library has no route from an extension to its type,
  so the table grows when a client needs a new one. The file also carries the kit's
  marker, `DockKitGenerated` set to true.
- `Contents/document.wflow` holds one Run Shell Script action, run by `/bin/zsh` with the <!-- claim-check: ignore -->
  selection passed as arguments, whose script is `PATH=<the install PATH>`, quoted, then
  the client's entry argv, quoted, then
  `--mode enqueue-and-drain --via-app --items "$@" || true`, so an installed Dock app
  is opened on the run (see "Opening the app on a queued run" above).
  The line always exits 0, because Automator shows its own modal alert whenever the
  step exits non-zero, quoting the script's last stderr line (a full path included);
  the notifications already say what happened. The CLI's own exit codes are unchanged
  for a person running it by hand.

**The menu image.** When the manifest names `app.menu_icon`, install-quick-action draws
it through signed_app's Inkscape step (`app_icon.render_png`), `MENU_IMAGE_PX` (36) pixels
square, Automator's size for a custom image, into a private temporary folder it removes
once the bytes are read. The bundle carries them as
`Contents/Resources/workflowCustomImageTemplate.png` (`CUSTOM_IMAGE_FILE`), and the <!-- claim-check: ignore -->
service entry's `NSIconName` names `workflowCustomImageTemplate` (`CUSTOM_IMAGE_NAME`):
the name Automator gives a Quick Action's custom image, with `Template` added so macOS
draws it as a template image, tinted for the menu in light and dark mode. signed_app is
imported only for that drawing, so the Quick Action's run path imports nothing new. When
signed_app is missing, the render fails, or a file cannot be read, install prints
`menu image not drawn (<reason>); the Quick Action keeps the system icon` to stderr and
installs with `NSActionTemplate`; it still exits 0. `build_workflow` and `install` take
the image as `menu_image`, the PNG's bytes, and without it build today's bundle.

**The bundle's icon.** System Settings' Quick Actions list (Finder's Quick Actions >
Customize…) shows each Quick Action by its bundle's Finder icon, which is Automator's robot unless
the bundle carries a custom one. So once the bundle is in place, install-quick-action
gives it the app's own icon as its custom Finder icon (`dk_quick_action_icon`), and the
list shows the app's icon. The icon is the one install-app puts in the Dock app:
signed_app's `app_icon.build_icns` draws `AppIcon.icns` from `app.icon` and
`app.small_icon` into a private temporary folder, removed once the icon is set. A custom
Finder icon is the folder's `Icon\r` file plus a flag in its Finder info, which
AppKit writes, so one `osascript` JavaScript call runs `NSWorkspace`'s
`setIcon:forFile:options:`, through the kit's bounded runner, with both paths as its
arguments, never in its text. The bundle is rewritten on every install, so every
reinstall sets the icon again. A manifest without an `app` section has no icon, and
nothing is set. When signed_app is missing, the drawing fails, or `osascript` refuses or
cannot run, install prints `Quick Action icon not set (<reason>); the Quick Actions
list shows Automator's icon` to stderr and still exits 0: the Quick Action works the same
without it.

The entry argv (the interpreter and the client's entry file, resolved) is the caller's,
baked in at install as the launchd installers bake theirs. The same manifest, argv and
`PATH` always build the same bytes: the workflow's UUIDs derive from the title.

**Finder's environment.** Finder runs the action's shell step with a minimal `PATH`,
believed to be `/usr/bin:/bin:/usr/sbin:/sbin` (to be confirmed by a live check), and zsh
run that way reads only `~/.zshenv`. So the install bakes in one variable, `PATH`, taken
from the shell that ran the install: install again after changing it. An empty or unset
`PATH` bakes nothing. No other variable is ever carried, since the bundle is a plain file
in the home's Library and a credential must never be written there: a tool's credentials
and state locations belong in its own config files, not in shell variables.

**Switching it on.** macOS lists a new Quick Action switched off, in neither menu, until
the person ticks it once in right-click > Quick Actions > Customize…. The tick is
stored in the services preferences under the action's menu title, so it survives a
reinstall under the same title. The kit never writes those preferences: install prints,
after its `installed <path>` line, one line saying what to right-click (a folder, or a
file of an accepted extension) and which title to tick.

**Relaunching Finder.** Finder keeps showing a Quick Action's old menu image, or none,
until it is relaunched, so every install or replacement ends with one more line:
`Relaunch Finder to see the menu image: hold Option, right-click Finder in the Dock, and
choose Relaunch.` (`RELAUNCH_FINDER_HINT`). The kit never relaunches Finder itself, since
the person may have Finder windows open.

**Install** builds the bundle in a hidden sibling folder, each file written whole, and
renames it into place. An earlier bundle carrying the marker is renamed aside first,
checked for the marker again once moved, and removed once the new one is in, or renamed
back if the swap fails. Anything else at the path (a plain file, a link, a bundle without
the marker, a person's own Quick Action of the same title) is refused and left untouched,
including one put there while the new bundle was being staged. If removing the old bundle
fails after the new one is in, that error is raised and the hidden old copy is left
beside it.

**Uninstall** removes the bundle only when it carries the marker, returns false when
nothing is there, and refuses anything else, untouched.

**Refreshing the Services menu.** install-quick-action ends by running
`/System/Library/CoreServices/pbs -update` through the notification runner, bounded by
its timeout, so the menu lists the new bundle without a log out; its new image waits for
a Finder relaunch ("Relaunching Finder" above). A refresh that fails, cannot run, or
times out prints `the Services menu was not refreshed; log out and in to see the change`
to stderr, and install still exits 0. Uninstall does not refresh; run that command by
hand if the menu still lists the action.

## The drainer

How the drainer runs the queue is in [dock_kit_drainer.md](dock_kit_drainer.md).

## Command line

A tool's entry script calls `dock_kit.main(manifest=<its manifest>, entry=<its own
file>)`; `samples/example_entry.py` is one. The options are named, never positional:

| Option | Meaning |
| --- | --- |
| `--mode` | Required: one of the modes below. |
| `--items` | The dropped files or folders; required by `enqueue` and `enqueue-and-drain` for item-scoped actions, omitted for `global` actions, and refused by the rest. |
| `--via-app` | `enqueue-and-drain` only: with the Dock app installed, open it on the first job queued, before the drain (what the Quick Action passes); a usage error beside any other mode. |
| `--yes` | `enqueue` and `enqueue-and-drain` only: queue a large folder's jobs without asking first (default: ask). |
| `--action` | The action those two queue the items for (default `run`); a name the manifest does not declare is a usage error, and the option is refused beside any other mode. |
| `--file` | The local file chosen for an action declaring `pick_file`; required by `enqueue` and `enqueue-and-drain` when `--action` declares `pick_file`, and refused otherwise. |
| `--job` | The job id `stop` and `remove` act on, given once; `forget` takes it once per run to remove. Required by those three, refused by the rest. |
| `--rows` | How many history rows `status` shows (default 5). |
| `--format` | `status` or `status-app` output: `text` (the default) or `json`, the status document below; refused beside any other mode. |
| `--python` | `install-app` only: `<role>=<path>`, the interpreter for a role the manifest's commands name, once per role; `=<path>` names the one the app runs the entry with (default: this interpreter). |
| `--signing-config` | `install-app` or `build-portable`: the signing setting naming the codesign identity (default `~/.config/swift_gate/signing.toml`, `~` being the home). |
| `--out-dir` | `build-portable` only: destination directory for the signed `.app` bundle (and notarized `.app.zip` when `--notarize-profile` is set). |
| `--formula` | `build-portable` only: Homebrew formula token resolved at runtime under `/opt/homebrew/opt/<formula>` or `/usr/local/opt/<formula>`. |
| `--python-rel` | `build-portable` only: prefix-relative Python interpreter path inside the formula (default `libexec/venv/bin/python`). |
| `--entry-rel` | `build-portable` only: prefix-relative dock entry script path inside the formula (default `libexec/dock/<entry filename>`). |
| `--secure-timestamp` | `build-portable` only: attach an Apple secure timestamp (`--timestamp`) when signing. |
| `--notarize-profile` | `build-portable` only: Keychain profile name for `xcrun notarytool` submission, stapling, Gatekeeper check, and release archiving (implies `--secure-timestamp`). |

| Mode | What it does |
| --- | --- |
| `enqueue` | Queues each item the manifest takes, for `--action`; refuses each other with a reason on stderr and a notification. |
| `drain` | Runs the queue, printing each item's summary and a count; each `{python:<role>}` is filled from the roles `install-app` recorded (a roles file that does not read is reported on stderr and left out, so a job needing a role fails alone as a missing interpreter). |
| `enqueue-and-drain` | Both, in turn: what the Quick Action and the Dock app run; with `--via-app`, the installed app is opened on the first job queued between the two. |
| `status` | The pending count, whether a drainer holds the lock, and the newest history rows, newest first; with `--format json`, the status document instead. |
| `stop` | Stops the running job `--job` by its action's own `stop` rule (see "Stop" in [dock_kit_drainer.md](dock_kit_drainer.md)) and prints the result, `stopped` or `killed after <N> s`; a refusal goes to stderr as `refused: <reason>`. A job whose action the manifest no longer declares is refused, since its own stop rule is unknown and a default signal could cut a write short. |
| `remove` | Takes the waiting job `--job` out of the queue and prints `removed <id>`; a job not waiting (claimed, finished, or never queued) is `<id>: not waiting (already started or gone)` on stderr. |
| `forget` | Removes each finished run named by a `--job` from the history, under the history lock, and prints `forgot <N>`, the count removed; an id the history does not hold (the running job's among them) is ignored. What the Dock app's Clear Checked, per-row clear, and age-out run. A run's own record file in its item stays, while any saved global-action record in `<state>/records/<job_id>.json` is removed. When an item's newest run goes while an older one stays, it also writes the item's cleared line, so no older row offers the item's actions (see "Queue and history"). |
| `install-quick-action` | On macOS, installs the Finder Quick Action, baking in this interpreter, the entry file, resolved, and this shell's `PATH`, gives the bundle the app's icon when the manifest has an `app` section, then prints how to switch it on once and that Finder needs a relaunch to show the menu image. |
| `uninstall-quick-action` | Removes the Finder Quick Action on macOS, leaving unrelated user entries untouched. |
| `install-app` | On macOS, builds, signs and installs the manifest's Dock app into `~/Applications`, then prints its path and a line on allowing its notifications ([dock_kit_app.md](dock_kit_app.md)). |
| `uninstall-app` | Removes the Dock app on macOS, only if the kit made it, with `app.json` and `app-notifications.json`; the queue, the history, `roles.json`, `app-seen.json`, and `app-settings.json` stay. |
| `status-app` | Checks whether the Dock app is installed and healthy on macOS; supports `--format text\|json` (exit `0` healthy, `1` missing or needs attention, `2` error or no `app` section). |
| `build-portable` | Builds and signs a portable Homebrew Dock app into `--out-dir` with hardened runtime and zero build-machine paths in `dock-app.json` (`homebrew` block only), skipping `~/Applications` and linked-worktree checks, and optionally notarizes it when `--notarize-profile` is given. |

Refused items are counted and reported per item, never silently dropped; the items the
manifest does take are still queued and run. An item that cannot even be checked (a
folder the kit may not read) is refused the same way, with the reason `it cannot be read:
<reason>`. `--rows` takes a whole number, zero or more; anything else is a usage error.

`remove` takes no lock: it unlinks the job's file, and a drainer's claim of the same
file settles any race (see "Removing a waiting job" under "Queue and history"). It never
waits, never turns a drainer away, and makes nothing in a fresh home. An id that is not a
job id is refused before anything is touched, as `could not run: not a job id`. `stop`
holds no lock either; `dk_stop` makes its own checks. `forget` checks every id first, so a
malformed one removes nothing.

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | Done: every item queued and every run exited 0 (or another drainer holds the queue); a job stopped or removed; runs forgotten, none included. |
| `1` | An item failed or was refused; a stop was refused; the job to remove was not waiting; an app build, sign, install or removal step failed. |
| `2` | The kit could not run: a bad manifest, a state folder it cannot write, a stopped queue, a Quick Action it may not replace, a malformed id to remove or forget, a history lock held too long, an app install or removal refused, or a usage error. |

These are the CLI's codes for a person running it by hand; the Quick Action's script
line discards them (`|| true`), so a drop from Finder always ends quietly and reports
through its notifications alone.

`status` reads only, in either format: it lists `pending/` without the lock, probes the
lock without taking it for longer than a moment, and reads the history and
`running.json`. It creates nothing.

### The status document

`--mode status --format json` prints one line of JSON, ASCII only, `format` 1. The Dock
app reads it (`app/README.md`), and refuses any other format; it ignores keys it does not
know, so a later kit may add one.

| Key | Holds |
| --- | --- |
| `format` | `1`. |
| `name` | The manifest's `name`. |
| `display_name`, `help_line` | The manifest's `app` section's, or `null` without one. |
| `choose_label` | The manifest's `app.choose_label`; left out, not `null`, when it names none. |
| `state_dir` | The state folder, absolute. |
| `history_file` | `history.jsonl` in it: the file the app watches. |
| `notifications_file` | `app-notifications.json` in it: where the app records whether it may post notifications. |
| `draining` | Whether a drainer holds the drain lock. |
| `waiting` | The jobs in `pending/`, oldest first: `job_id`, `item` (absolute) and `action`. A file there that is not a job is left out, and left for the next drainer to set aside. |
| `running` | `null`, or the running job: `job_id`, `item`, `action`, `started`, `progress` (`null` before the first progress line), `progress_values` (the progress pattern's named groups behind `progress`, each as text, an unmatched one empty; `null` before the first progress line, and from a drainer from before they were kept), `record` (the run's record file, relative to the item, from its first streamed record line; `null` before one), `record_base` (the absolute folder `record` is relative to instead when the action's record sits under a `folder` setting, else `null`) and `grace_seconds`, the action's stop grace (see below). |
| `history` | The newest `--rows` records, newest first: `job_id`, `item`, `action`, `exit_code`, `summary`, `started`, `ended`, `values`, `record` and `record_base` (`null` on every row without one, so the key is always there), a line from before those last four existed read with their defaults. |
| `skipped_history_lines` | History lines that were not records, a torn last line included; a cleared line is not counted. |
| `history_total` | Every record the history holds, past `--rows` too, so the app can tell whether `history` is all of it. |
| `cleared_items` | Each item whose newest run `forget` removed while an older run of it stays, with no run of it since, in the order their cleared lines stand (see "Queue and history"): the app offers no action on its rows. |
| `actions` | Each action, `run` first, in button order: `name`, `label`, `confirm` (or `null`), `offer_when`, `null` or the manifest's own object form, `{"field": ..., "above": ..., "reason": ...}` (`reason` `null` when the manifest gives none), `symbol` (the action's SF Symbol, or `null`), `tracks`, the action's own tracks guide in the top-level `tracks`'s shape, or `null` for an action read through the top-level one, `offered_on`, the actions on whose rows it is offered (`["run"]` when the manifest gives none, `[]` for global actions), `pictures`, `null` or a list of `{"label": ..., "files": [...], "action": ...}`, and `scope` (`"global"` when global, omitted for item actions). Optional fields left out when undeclared: `media` (in the top-level shape), `callouts` (with `above` filled in), `again_label` (on `run`), `pick_file` (`{"extensions": [...], "prompt": ..., "in_item": ...}`), `group`, `group_symbol`, `subgroup`, `offer_without_record` (`true` when set), and `requires_setting` (`false` when set on a global action). `offer_when` also holds `because`, a list of `{"field": ..., "above": ..., "reason": ...}`, empty when the manifest gives none. |
| `tracks` | The manifest's `tracks` section in its own shape, or `null`; `overrides`, `reasons` and `notes` are always present, empty (`[]`, `[]`, `{}`) when the manifest leaves them out, while `changes`, `run_notes`, and `run_errors` are themselves left out. |
| `media` | The manifest's `media` with both labels filled in; left out, not `null`, without one. |
| `cover` | The manifest's `app.cover`, `{"files": [...], "embedded": ...}`, or `null` without one; each of `row_thumbnail`, `show_on_finished` and `show_squareness` is there, `true`, only when the manifest turns it on. |

`running` is shown only while a drainer holds the lock: a `running.json` with none is one
a stopped drainer left, and the next drainer removes it. The process group and the
drainer's pid in `running.json` are never printed. `grace_seconds` is there because
`stop` waits out the whole grace before it kills, so a caller bounds its wait for `stop`
by the grace plus a margin. It is a JSON number, and it is left out (never `null`) for
an action the manifest does not declare, which `stop` refuses.

## The Dock app

A Dock app, built from the Swift package in `app/`, enqueues into this same spool and
reads this same history through the command line above: a drop on its Dock icon runs
`enqueue-and-drain`, its window reads `status --format json`, and its Stop and Remove
buttons run `stop` and `remove`. `app/README.md` describes its tested core, and
[dock_kit_app.md](dock_kit_app.md) how `install-app` builds and installs it from a
manifest's `app` section. The runner's own notifications carry no click action, so
nothing in them opens the item; the hand-off above is how a finished item reaches the
app's.

## Samples

`samples/manifest.json` is the example tool with named actions and an `app` section
(its two drawings in `samples/icon/`), and
`samples/example_tool.py` the stand-in tool it runs. `samples/example_entry.py` is the
entry script a tool ships: it puts the kit and its sibling libraries on `sys.path`, found
from its own location, and calls `dock_kit.main`. `samples/README.md` runs the three by
hand under a temporary `HOME`, `enqueue`, `drain`, `status --format json`, `stop` and
`remove` included, with the expected output and history line. `samples/stdout.txt` is a
run's stdout for the manifest, and `samples/summary.txt` the summary that stdout renders
to; `test_dock_kit.py` holds the two equal. `tests/test_dk_status_live.py` runs the entry
through a shell and holds its status document to the app's own decoding fixtures.
