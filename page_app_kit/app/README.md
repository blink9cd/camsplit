# The page app

The Swift package behind the Dock app a page-app manifest installs: one window holding the
client's web page, and a bridge that lets the page run only the actions the install baked into
the bundle. It names no tool: what it runs comes from the settings the install seals into the
bundle, and what it shows comes from the client's own web folder.

The package holds three targets:

- `PageAppCore`, a tested core of plain types, policy, and self-contained secret file storage
  with no `Process` and no WebKit, measured at 100% region coverage by `swift_gate`.
- `PageAppLive`, the real-host layer: the window and its web view, the menus, the panels, the
  request files, and the runner. Exported as a library product so an external Swift host
  (such as a `menubar_kit` tray app) can open and drive a `PageWindow` and `BridgeHandler`
  in-process. It holds no decision a test could reach in the core, so it is kept out of the
  coverage bar the way `dock_kit`'s live layer is (`[tool.swift_gate] exclude` in the
  repository's `pyproject.toml`), and `PageAppLiveTests` proves its boundaries instead.
- `page-app`, the executable, which only starts `PageAppLive`.

It depends on `menubar_kit`'s Swift package for the process runner (`ProcessCommandRunner`):
`posix_spawn` with no shell, each run in a process group of its own, and a cancel handle that
kills the group.

## What PageAppCore does

| Piece | Job |
| --- | --- |
| `AppSettings`, `ActionSpec`, `MenuItemSpec`, `SecretSpec` | Decode the baked `page-app.json`: `name`, `display_name`, `python`, and `actions`, each with `command`, `timeout_seconds`, and `cancelable`, and the optional `menu_items` (none when absent), each `{"item", "title", "key"}`, `settings_menu` (false when absent), `open_file_extensions` (empty when absent), `secrets` (empty when absent), and `doctor_action` (nil when absent; must name a declared action). Unknown keys are ignored. Refused: an action named like a native action, a command that does not hold `{python}` and `{request}` exactly once each as whole elements, a time limit that is not positive, a `menu_items` list of more than 8, with an `item` outside `^[a-z][a-z0-9-]{0,31}$` or naming `close`, `doctor`, `new`, `open`, `open-recent`, or `settings` (`MenuItemSpec.fixedItems`), a `title` that is not 1 to 40 characters or holds a control or format character (Unicode category Cc or Cf), a `key` that is not one letter `a` to `z` or empty or is one of `MenuItemSpec.fixedKeys` (the letters the fixed menus already use), two items sharing an `item` or a non-empty `key`, `open_file_extensions` with more than 16 entries, duplicates, an entry outside `^\.[a-z0-9]{1,16}$`, or a denied launchable, script, installer, or bundle extension (`AppSettings.deniedOpenFileExtensions`), or `secrets` with more than 16 entries, duplicate ids/targets, invalid `~/` targets, invalid `env_key`, or non-user-only `mode`. |
| `decodeMessage`, `messageID` | Check one posted message: a JSON object of at most 4 MiB encoded, an `id` matching `^[A-Za-z0-9-]{1,64}$`, a string `action`, and an object `request`; then the action must be native or in the baked allowlist. `open-settings` and `sync-window` are refused with a `native` error when `settings.settingsMenu` is `false`. `messageID` gives back a well-formed id, so a refusal can be answered with it (or with null). |
| `NativeAction`, `NativeRequest`, `ConfirmRequest`, `OpenFilePolicy`, `SecretStore` | The thirteen actions answered in Swift (`choose-folder`, `choose-file`, `save-file`, `reveal`, `open-recent`, `cancel`, `confirm`, `open-file`, `open-settings`, `sync-window`, `open-secret-sheet`, `secret-status`, `render-pdf`) and their typed request fields. `confirm` takes `title` (1 to 120 characters), `message` (1 to 2000), and `confirm`, the button's label (1 to 40); none may hold a control or format character (Unicode category Cc or Cf: a zero-width character, a bidirectional mark, embedding, override, or isolate can hide or reorder words) except a newline in `message`. A request over a limit is a `native` error and shows no sheet; `ConfirmRequest` checks its limits as it decodes, so none is ever decoded unchecked. Lengths count Unicode scalars, as the Python half counts characters. `confirmSheetCancels` names the keys that answer the sheet's Cancel: Return, keypad Enter, and Escape, unmodified. `OpenFilePolicy` enforces the pure path (non-empty, absolute, no trailing slash, no control or format characters), regular-file, Finder-alias, ASCII extension-allowlist, package, and executable checks for `open-file`, without leaking resolved paths in error messages. `open-settings` takes an optional `target` (null or string, at most 64 scalars, no Cc or Cf scalars, no unknown keys). `sync-window` takes a required JSON object `state` (at most 262,144 UTF-8 bytes serialized, no unknown keys). `choose-file` accepts optional `extensions` and optional `directories` (boolean, default `false`; when `true`, the panel allows selecting either a matching file or a regular folder by adding `UTType.folder`). `open-secret-sheet` and `secret-status` take a required non-empty `id` with no unknown keys; `SecretStore` resolves `~/` safely (refusing traversal and symlinks), checks `fstatat` status without reading secret contents (accepting user-only `0400` alongside `0600`), writes atomically (`O_EXCL`, `O_NOFOLLOW`, `fchmod`, `fsync`, `rename`, creating parent folders at `0700`), tightens loose regular files with `O_NOFOLLOW` and `fchmod`, removes or atomically replaces leaf symlinks (never parent-directory symlinks), and removes files safely. |
| `buildArgv` | The argv for a backend action: the template with `{python}` and `{request}` replaced as whole elements. Nothing is joined, quoted, or split; the live layer spawns it with no shell. |
| `BusyGate` | One backend action at a time: a second `begin` is answered `busy` until `end`. Native actions, `cancel` above all, never pass through it. |
| `OutcomeFacts`, `shapeReply` | The reply to a backend run. A cancel, then a timeout, win; otherwise stdout passes through as `reply` only if it is one JSON object with `schema` 1, whatever the exit status. Anything else is a `backend` error: `the reply is larger than 1 MiB, the most the app reads` when stdout reached the runner's cap (`outputCap`), else the stderr tail, or a note naming the exit status when stderr is empty. |
| `BridgeError`, `shapeError` | Every failure, as `{"id", "ok": false, "error": {"kind", "detail"}}` with the kinds `busy`, `unknown-action`, `bad-message`, `timeout`, `canceled`, `backend`, and `native`. |
| `NativeReply`, `shapeNativeReply` | A native action's success: `{"path": str or null}` for `choose-folder`, `choose-file`, and `save-file` (null when the panel is dismissed), `{}` for `reveal`, `open-recent`, `cancel`, `open-file`, `open-settings`, and `sync-window`, `{"confirmed": bool}` for `confirm`, and `{"id": str, "configured": bool, "mode_ok": bool}` for `open-secret-sheet` and `secret-status`. |
| `PageEvent`, `shapeEvent` | Unasked events: `{"event": "menu", "item": ...}` (the fixed `new`, `open`, `close`, `settings`, and `doctor`, optionally with `"target"` when non-null, or a declared item's id), `{"event": "menu", "item": "open-recent", "path": ...}` when File > Open Recent names a folder that is still there, `{"event": "recent-missing", "path": ...}` when it names one that is gone, and `{"event": "window-sync", "state": <object>}` when a peer window syncs state. |
| `SettingsTrust` | The launch-time trust decision. A release build reads `page-app.json` only while its own signature checks out (running code and code on disk, resources included), names a page app's bundle id (`local.pageappkit.<name>`, matching the settings' `name`), holds the settings file as its own resource, and seals the web folder's `index.html`; and it decodes only bytes whose SHA-256 is the one the signature seals. A debug build checks nothing. |
| `receiveScript` | The script that hands one reply or event to the page: `pageApp.receive("<json>")`, the JSON text as one escaped string literal for the page to `JSON.parse`. It is never an object literal, which would read a `__proto__` key as the prototype rather than an own property. |
| `PageScheme`, `pageResource`, `pageMIMEType` | The page's own URL scheme, `page-app://app/`, and which file of the web folder a request names. Only `GET` (or no method) on that scheme and that exact host, with no user, password, or port, is served; the decoded path is refused outright, never folded, when any component is empty, `.`, `..`, or begins with a dot, or when the encoded path holds `%00`, `%2F`, or `%5C`. Each refusal carries its HTTP status (403, 404, 405, 413, and 500 for a file that opens but cannot be read). The MIME type comes from the extension, with UTF-8 declared for the text types; a file past `PageScheme.maxFileBytes` (16 MiB) is refused. `pageNavigationAllowed` lets a frame inside the page show any file served, and the main frame only `index.html`. `PageScheme.contentSecurityPolicy` is the policy every response carries as a header, no wider than the client's meta policy, and `PageScheme.isPageOrigin` compares a frame's origin to the page's exactly. |
| `isInsideWebRoot` | Whether a file URL lies inside the web folder (its path percent-decoded, then `..` folded away, whole path components only, so a `%2E%2E` or a `%2F` climbs no further than its plain form); every other scheme is outside. The scheme handler holds each file it opened to it, by the path the open descriptor reports. |

Every reply and event is compact JSON text with sorted keys and unescaped slashes, which
`receiveScript` hands to `pageApp.receive` as one string. Should an object ever fail to encode, the reply is a
hand-written `backend` error, `the reply could not be encoded`, carrying the id when it is well
formed and null otherwise, so the page is never left waiting.

The refusal wording and the message limits (`MessageRule`, `ReplyText`) are internal: the page
matches on an error's `kind`, and the tests reach the wording through `@testable import`.

## What PageAppLive does

| Piece | Job |
| --- | --- |
| `AppDelegate`, `PageApp`, `SettingsFile`, `CodeSeal` | A regular Dock app. At launch a release build checks its own signature (`SecCodeCheckValidity` on the running code, `SecStaticCodeCheckValidity` with resources on the code on disk), reads `page-app.json` once (never through a link), and admits it through `SettingsTrust`; any failure is an alert and a quit. Because the strict resource check covers the whole bundle, a changed, added, or removed file in the web folder fails it too, and the seal must hold the page's `index.html`. The main window then opens over the page in the `web` folder beside the sealed settings file, and the menus are built. When `settings_menu` is true, it also preloads a hidden `settingsPage` over `index.html#settings`, routes `Cmd-,` to show `settingsPage` and post the `settings` menu event, and routes `Cmd-W` to close `settingsPage` when it is key or owns the active sheet (never leaking `close` to the main window). Quitting while an action runs kills its process group and waits for the run to report before the app exits. Closing the main window keeps the app and the page; clicking the Dock icon brings back a closed or miniaturized main window, even while Settings is open. |
| `PageWindow` | One window holding a `WKWebView` with a non-persistent data store, loading `page-app://app/index.html` (`.main` style) or `page-app://app/index.html#settings` (`.settings` style, 620 x 620 initial, 480 x 440 min, titled/closable/resizable, autosaved as `PageAppSettingsWindow`) through `PageSchemeHandler`. Not `loadFileURL`: a `file://` page has an opaque origin, and WebKit refuses its module scripts, which are fetched in CORS mode. The navigation delegate allows only what `pageNavigationAllowed` allows, so `file:`, every other scheme and host, the network, and in the main frame any file but `index.html` are refused and reported through `navigationRefused`; WebKit itself already refuses a `file:` navigation from a page of another scheme. Navigation is all the delegate governs: what the page may fetch is set by the header policy and the page's own meta policy, whose `'self'` is that scheme and host. The header policy admits no inline script, so a client's page loads its scripts from files. Messages posted to `window.webkit.messageHandlers.pageApp` reach the bridge only from the main frame of the page's own origin; a frame inside the page, or a page of any other origin, cannot speak for it. A reply is delivered through `receiveScript`, as JSON text the page parses; messages delivered before the page is ready are buffered in order and handed over once it is. Ready means loaded and with `pageApp.receive` set up: WebKit can report a page finished before its module script has run, so after `webView(_:didFinish:)` the window asks the page until it is ready, for up to a minute, and a later message asks again. |
| `PageSchemeHandler` | Serves the page's scheme from the `web` folder. Each task is answered whole inside `start`, so a later `stop` has nothing left to cancel and WebKit is never answered twice. The file is opened with `O_NOFOLLOW` (a link there is never followed) and the open descriptor's own path, from `F_GETPATH`, must lie inside the folder (a linked folder on the way cannot lead out); it must be a regular file within the cap, and it is opened with `O_NONBLOCK`, so a FIFO is refused at once rather than waiting for a writer. Every response sends `X-Content-Type-Options: nosniff` and the header policy; should a response with them not be made, the task fails rather than send a body without them. A refusal is an HTTP response with the refusal's status and reason, never a crash. |
| `BridgeHandler` | Answers each message with per-window `WindowRole` (`.main`, `.settings`) routing: a refusal with `shapeError` back to the requesting window; a backend action through `BusyGate`, a check that the baked interpreter still exists (else a `backend` error naming its path), a request file, `buildArgv`, and the runner, its outcome shaped by `shapeReply` and delivered to the requesting window; a native action through the panels (anchored to the requesting window) and the file system, plus `open-settings` (invoking `showSettings` and delivering a `menu`/`settings` event to `.settings`) and `sync-window` (delivering a `window-sync` event to the peer window). It needs no web view: the runner, the panels, the recent folders, the request folder, `showSettings`, and the `receive` closure are all handed in. |
| `NativePanels`, `AppKitPanels`, `SaveCopy`, `OpenFile` | The folder, file, and save panels (sheets on the window), the `confirm` sheet, Finder's reveal, and default-app `open-file`. The confirm sheet is a warning-style `NSAlert` on the window whose default button is Cancel; Return, keypad Enter, and Escape all answer Cancel through a local key monitor that lives while the sheet does (once shown, an alert moves Return to the window's default button cell, which drops Cancel's own Escape binding, so no one key setting gives both), and the confirm button has no key equivalent, so only a click confirms. `alertShown` is a test hook that hands over each confirm alert once shown. `save-file` copies only a regular file (a link or a folder is refused, naming the path), refuses a destination that is a folder, writes the copy to a new file beside the destination, and renames it into place, so a failed copy leaves what was there intact. `OpenFile` resolves `open-file` paths with `realpath`, pins them via `O_NOFOLLOW`, `fstat`, and `F_GETPATH`, inspects URL resource values (refusing Finder aliases, symlinks, packages, and non-regular files), requires `access(..., X_OK)` to fail with `EACCES`, and checks `OpenFilePolicy` before calling `NSWorkspace.shared.isFilePackage`. |
| `RequestFiles` | One request file per run, named `<UUID>.json` and made with `O_EXCL` and mode 0600 in `~/Library/Application Support/<name>-page-app/requests` (made 0700), derived from the system's Application Support folder, written in full (a partial or interrupted write resumes), and removed when the run ends, however it ends. The folder must be a real directory the user owns: it is checked with `lstat`, opened with `O_NOFOLLOW` and proven the same folder, and every file is made and removed relative to it. A link, a file, or another user's folder there is refused with a `backend` error naming the folder, and nothing in it is written or removed. Request files left by a run the app never finished are removed when the bridge starts; any other name there is left alone. |
| `RecentFolders`, `MenuBuilder` | The app menu adds `Settings…` (`Cmd-,`) when `settings_menu` is true and `Preflight / Doctor…` when `doctor_action` is set, after `About <app>`. File holds New, Open, Open Recent, and Close, then, after a separator, the items the settings declare, in order, each with its `key` as its Command-key equivalent. Open Recent is kept in the app's own defaults as paths only, newest first, at most ten. The page records a folder by posting `open-recent` with its path after it opens it. A folder that is gone, whether the page names it or the menu does, is dropped and the page hears `recent-missing`. |
| `BackendRunner`, `LiveBackendRunner` | The seam over `ProcessCommandRunner.start`; `outcomeFacts` maps its outcome and the handle's cancel flag to `OutcomeFacts`, the action's time limit and the runner's output cap included. |

Rules the live layer keeps:

- A reply is at most 1 MiB: the runner (`ProcessCommandRunner.maxOutputBytes`) keeps the first
  1 MiB of a backend's stdout and drops the rest, so a longer envelope cannot parse, and the
  page hears `the reply is larger than 1 MiB, the most the app reads`. A backend that writes
  files before it replies (a run that publishes a result, say) has written them by then, so a
  client whose replies can grow that large should keep them smaller, or say so to its operator.
- `cancel` is always accepted. With nothing running it does nothing; for an action whose
  settings say `cancelable: false` it is refused with a `native` error and the run goes on.
- File > New, Open, Close, App > Settings… (when `settings_menu` is true), App > Preflight /
  Doctor… (when `doctor_action` is set), and each declared item post `menu` events and do nothing
  else: the page decides what each means. A client that wants an item, such as an export, declares
  it in its manifest's `menu_items`; the kit names none.
- `confirm`, like every native action, never passes through the busy gate: it is answered
  while a backend action runs, and refuses nothing for being busy.

## Why the checks sit here

The baked settings are sealed by the bundle's signature, so they are the whole allowlist: the
page can name only an action they list. Keeping every check that decides what runs in this
pure core means each one is proven by a test, not by a live run.

## Testing

From the repository root, on macOS:

```bash
python swift_gate/swift_gate.py --path page_app_kit/app
```

`PageAppLiveTests` drives `BridgeHandler` with `/bin/sh` backends, fake panels, a request
folder, and a defaults suite of each test's own, and loads a page of its own into a real
`WKWebView` to prove the message round trip and the page's confinement: a `fetch` or
`XMLHttpRequest` of a climb, a `file:` URL, or another host is refused, and the page's own
policy admits its module script, stylesheet, and `data:` image while the header policy refuses
an inline script, and a main frame of another origin is not heard. `SchemeHandlerTests` drives the
scheme handler directly with a recording task. `ConfirmSheetTests` shows the real confirm
sheet over a window of its own and sends Return and Escape through `NSApplication.sendEvent`,
each answering `confirmed: false`; `MenuBuilderTests` builds File over declared items and
chooses one, which posts its `menu` event, and holds the fixed menus' key letters equal to
`MenuItemSpec.fixedKeys`. One test, `test_real_backend_roundtrip`, runs a
client's real backend and is skipped unless both of these are set:

| Variable | Value |
| --- | --- |
| `PAGE_APP_KIT_LIVE_ARGV` | The backend's argv as a JSON list of strings: the real interpreter first, and `{request}` exactly once. |
| `PAGE_APP_KIT_LIVE_REQUEST` | A file holding the request object the page would post. |

It runs one action through the bridge and requires the reply to be `ok: true` with the
envelope's `schema` 1 and `exit` 0, or the exit `PAGE_APP_KIT_LIVE_EXIT` names when it is
set: a client whose real sample run exits 1 by design (it writes its output and lists items
to review) sets 1 there. Set but not a whole number, the test is skipped.

A second, `test_real_backend_cancel`, stops a real run with the native `cancel`, and is
skipped unless `PAGE_APP_KIT_LIVE_ARGV` and both of these are set:

| Variable | Value |
| --- | --- |
| `PAGE_APP_KIT_LIVE_CANCEL_REQUEST` | A file holding a request whose run lasts long enough to be stopped. |
| `PAGE_APP_KIT_LIVE_CANCEL_WHEN` | A folder the backend fills once its run is under way; `cancel` is sent as soon as it holds an entry. |

It requires the cancel to be accepted while the run is still in flight, and the run to end
`canceled` once its process group is killed. What the stopped backend left behind is the
client's to check, in the harness that sets the variables.

A third, `test_real_page_loads`, loads a client's real page through `PageWindow`, as the app
loads it, and is skipped unless both of these are set:

| Variable | Value |
| --- | --- |
| `PAGE_APP_KIT_LIVE_WEB_ROOT` | The folder holding the page's `index.html`, such as a built bundle's `Contents/Resources/web`. |
| `PAGE_APP_KIT_LIVE_WEB_STYLE` | A JSON object `{"selector": ..., "property": ..., "value": ...}`: the computed `property` of the first element `selector` matches must read `value`. |

It requires the page's own scripts to have set up `window.pageApp.receive` and the named
rule of its own stylesheet to have applied, under the page's own Content-Security-Policy.
The other live tests load inline pages, so this is the one that proves a client's scripts
and stylesheet load in the app's web view at all. One more variable is optional:

| Variable | Value |
| --- | --- |
| `PAGE_APP_KIT_LIVE_WEB_GLOBALS` | A JSON list of names the page's classic scripts must set as properties of `window` (a top-level `const` or `class` is not one), such as a vendored script's global. |

A fourth, `test_real_page_confirm_sheet`, loads the same page and is skipped unless both of
the variables above and this one are set:

| Variable | Value |
| --- | --- |
| `PAGE_APP_KIT_LIVE_CONFIRM` | A JSON object `{"title", "message", "confirm"}`: the words the client's page shows in its native `confirm`. |

It wires the bridge over the page as the app does (the real panels on the page's window,
each reply delivered to the page), has the page itself post `confirm` with those words, and
requires the warning sheet on the page's window, Escape to answer `confirmed: false`, and a
click on the confirm button `confirmed: true`.

`Tests/PageAppCoreTests/Fixtures` holds copies of the kit's `samples/messages`. The oversize
message is generated in the tests, one byte over the cap and exactly at it, rather than
committed.
