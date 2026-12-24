# signed_app

The generic steps behind a small signed macOS app built from a Swift package and run
under launchd: build it, assemble its `.app` bundle, sign and verify it, and put it in
place. It is a shared library with no command line, like `launchd_agent`; an app's own
CLI supplies its names, its package, its folders, and its messages, and calls these
steps. The dock kit calls it to build, sign, and install the Dock app
([`dock_kit_app.md`](../dock_kit/dock_kit_app.md)), and `page_app_kit` to do the same for
the review app ([`page_app_kit.md`](../page_app_kit/page_app_kit.md)).

## Why a library

Every signed app here needs the same careful steps: a build that never writes into the
checkout or a shared temporary folder, a signing identity that never reaches any output,
folders no other user can swap a link into, and an upgrade done in one atomic step:
macOS's `renamex_np` with `RENAME_SWAP` exchanges the new bundle and the old one, so a
bundle is at the installed path at every moment, a crash included, and a failed exchange
moves nothing. The old bundle ends in the staging folder, which the caller removes. An
install killed partway leaves its staging folder behind, and a later install removes it
once the process that made it is gone.
Writing them once keeps one set of tests and one set of fixes behind every app.

## The modules

The modules live in `src/`. A caller reaches them by importing `signed_app.py`, the front
module beside it, which puts `src/` on `sys.path` and then the shared libraries those
modules import (`atomic_write`, `bounded_run`, `launchd_agent`, swift_gate's `src/` and `inkscape_locate`), each at one
fixed place directly under the project root. The dock kit's callers find `signed_app.py`
through the shared libraries this project's `pyproject.toml` names, and `page_app_kit`
finds it in the folder of that name at the root.

| Module | What it holds |
| --- | --- |
| `app_host` | `Host`, every process-level fact a command reads (home, uid, pid, entry script, clocks, sleep, launchctl, the bounded tool runner, the two streams, and the fstab an app's installer may hand its agent's environment seam, None for none), so a test replaces each one; `tool_environment`, the untranslated, git-location-free environment for swift, codesign and git (swift_gate's one `git_environment`, under this name); `system_tool_environment`, which also strips `CODESIGN_ALLOCATE` and `DYLD_*` for `SYSTEM_TOOLS`; `SYSTEM_TOOLS` and `system_tool_argv`, which pin a bare `codesign`, `sips` or `iconutil` to its `/usr/bin` path (as well as `ditto` and `xcrun` under `/usr/bin` and `spctl` under `/usr/sbin` for notarization) and `lsregister` to its LaunchServices framework path; `real_host`, this process's, with the fstab its app names, whose runner applies that pin. |
| `app_bundle` | `Refused` (exit 2) and `BuildFailed` (exit 1); `BundleSpec`, the read-only names a bundle needs; `swift_build`, a release build into a scratch folder the caller made private, finding the product through `--show-bin-path`; `info_plist` and `MINIMUM_SYSTEM`, re-exported from `app_plist`; `assemble`, whose optional keyword `resources` (a mapping of a plain destination name to a regular file or directory tree to copy, empty by default) copies each file or recursive directory tree into `Contents/Resources/`, refusing a name that is not one plain file name and refusing symlinks at the root or anywhere inside a tree, while a caller passing none gets the bundle it always did, with no Resources folder; `bundle_executable`, where the executable sits inside a bundle; `ADHOC_IDENTITY` (`"-"`) and `read_identity`, through swift_gate's reader, refusing a setting inside a checkout or malformed, and with `allow_adhoc=True` returning `ADHOC_IDENTITY` (calling optional `warn` when provided) if `signing.toml` is absent instead of raising `Refused`; `sign_bundle`, which signs then verifies strictly, after `require_signable_folder` refuses an output folder that is not a secure path and returns it resolved, signing at that resolved path, with the call `sign_argv` builds (see *Hardened runtime and entitlements*); `verify_argv`, which with an optional `requirement` also demands that requirement of the signer (`-R=<text>`; a valid signature that does not meet it exits `REQUIREMENT_UNMET_EXIT`); and `designated_requirement`, the signature's designated requirement as `codesign -d -r-` states it, for an app to record and demand later. It names the signing certificate, so it never appears in a message. |
| `app_plist` | `info_plist`, the bundle's Info.plist, with the caller's Automation prompt, if any (an app that sends no Apple events passes none, and its bundle states no `NSAppleEventsUsageDescription`), the keyword `ui_element` (True by default, a menu-bar app; False, a regular Dock app, see *Dock apps*), and any `extra` keys merged last; `MINIMUM_SYSTEM`, the `LSMinimumSystemVersion` it writes, which must equal the package's platform floor. `app_bundle` re-exports both, so a caller reaching them there is unchanged. |
| `app_install` | `make_private`, which makes a folder and its missing parents mode 0700 through descriptors, refusing a link, another user's folder, or one it cannot read; `swap_in`, the one-step bundle swap (an exchange through `exchange_paths`, after which an entry spelled otherwise, as a case-only rename leaves on a volume that ignores case, takes the exact name; or a plain rename for a first install); `same_entry`, which tells two paths apart by the entry they name (device and inode, never following a link), never by spelling; `sweep_stale_work`, which removes the `.staging-<pid>` and `.old-<pid>-<name>` work folders of installs whose process is gone, never a link or a file, warning on one it cannot remove; `refuse_linked_worktree`, which refuses an entry script in a linked git worktree. |
| `app_icon` | `build_icns`, which produces `<out_dir>/AppIcon.icns` locally from an SVG: by default (`use_prebuilt=True`), if a sibling `AppIcon.icns` already sits beside `svg`, it is copied directly without invoking Inkscape, `sips`, or `iconutil` (delete that sibling file or call `build_icns(..., use_prebuilt=False)` to force a fresh render after editing the SVGs). Otherwise Inkscape (found by `inkscape_locate`, render_svg's lookup too, so one `INKSCAPE` override steers both) renders it once at `RENDER_PX` pixels, `sips` resizes that render to the sizes an iconset holds (`ICONSET`, Apple's names), and `iconutil` packs them. `inkscape_locate` is imported lazily inside `inkscape()`, so importing `app_icon` or copying a prebuilt `AppIcon.icns` does not require it. An optional `small_svg` is rendered once more, at the same size, and supplies the images of `SMALL_MAX_PX` pixels or fewer, where an icon's fine detail turns to noise; without one the main render feeds every size. Each step runs through the caller's run seam, bounded by `STEP_TIMEOUT_S`, and its output is confirmed before the next starts; one that fails, cannot run, times out, or writes nothing is `BuildFailed` naming the tool. An earlier `.icns` is removed first and the work folder is a temporary one inside `out_dir`, so only the new `.icns` is left. `ICNS_NAME` and `ICON_FILE_KEY` are the file name for `assemble`'s `resources` and the Info.plist's `CFBundleIconFile` value. `render_png` is that Inkscape step alone, for an image that is not an app icon: one SVG drawn once into a PNG `side` pixels square, through the same seam and checks, answering the PNG's path. |
| `app_location` | `require_app_folder`, `register`, `unregister`, `agent_plists`, `agents_naming`, `retire_legacy`, `report_retirement`, `legacy_reason`, `Retirement`, `LSREGISTER_TIMEOUT_S`, and the retirement outcome constants `RETIRED`, `ABSENT`, `KEPT` (see *Where an app lives: app_location*). |
| `sa_notarize` | `NotarizeResult`, `notarize_bundle`, and the step timeout constants (`DITTO_TIMEOUT_S`, `NOTARIZE_TIMEOUT_S`, `STAPLER_TIMEOUT_S`, `SPCTL_TIMEOUT_S`): validates the Keychain profile, bundle, and output folder, archives with `ditto`, submits and waits via `xcrun notarytool submit --keychain-profile`, staples and validates with `xcrun stapler`, verifies Gatekeeper acceptance with `spctl -a -vv -t exec`, re-archives the stapled bundle, and writes the final zip atomically with its SHA-256 hex digest (see *Notarization: sa_notarize*). |

## Dock apps

`info_plist` writes a menu-bar app by default: `LSUIElement` is true, so the app shows
no Dock icon and no menu bar of its own, as every tray and helper here wants. A caller
building a regular app, one with a Dock icon, a menu bar, and windows, passes
`ui_element=False`, and the property list then carries no `LSUIElement` key at all
rather than a false one, which is how a regular app's plist reads. The keyword exists
so that a Dock app states what it is; `extra` could set the key too, but only by
overriding a default by hand. The default is unchanged, so every existing caller's
plist stays byte for byte the same.

## What a caller supplies

- **Names:** any object with read-only `bundle_id`, `display_name`, `executable`,
  `version` and `app_name` satisfies `BundleSpec`; each app passes its layout.
- **Words:** the Automation prompt, if the app sends Apple events, and every message that
  names the app, stay with the caller, so an app's output does not change when a step
  moves here.
- **Folders:** the package, the scratch folder (made private first, with `make_private`),
  the output folder, and the signing setting's path.

## Hardened runtime, entitlements, and secure timestamps

`sign_bundle` signs with `codesign --force --sign <identity> --timestamp=none` by
default. A caller opts in to three more options, each a keyword argument that is off
unless given:

| Argument | Adds | Effect |
| --- | --- | --- |
| `hardened_runtime=True` | `--options runtime` | The loader ignores `DYLD_` variables in the app and loads only libraries Apple or the app's own team signed |
| `entitlements=<path>` | `--entitlements <path>` | The property list at the path is signed in as the app's entitlements |
| `secure_timestamp=True` | `--timestamp` (replaces `--timestamp=none`) | Requests a secure timestamp from Apple's timestamp authority, required for notarization; refused with `ADHOC_IDENTITY` (`"-"`) |

A caller opts in when its app is the process macOS charges Apple events to, so that no
`DYLD_` variable and no library another team signed is loaded into it. A caller that
passes neither keeps the exact call it had before the options existed. Turning the
runtime on for an app is a change to measure first: it refuses any library that neither
Apple nor the app's own team signed. Pass `secure_timestamp=True` alongside
`hardened_runtime=True` when signing a Developer ID bundle for notarization.

## Notarization: sa_notarize

`sa_notarize.notarize_bundle(host, bundle, *, keychain_profile, out_zip, work_dir=None)`
runs Apple's notarization pipeline on an already signed bundle through `host.run`:

1. Validates `keychain_profile` (`^[A-Za-z0-9._-]{1,64}$`, no leading `-`), `bundle`
   (real user-owned directory inside a signable folder), and `out_zip` (file inside a
   signable folder, never a symlink or directory).
2. Archives `bundle` into a private (`0700`) staging folder with
   `ditto -c -k --keepParent` (`DITTO_TIMEOUT_S`).
3. Submits and waits with
   `xcrun notarytool submit <zip> --keychain-profile <profile> --wait --output-format json`
   (`NOTARIZE_TIMEOUT_S`), requiring exit `0`, valid JSON, a non-empty `id`, and
   `"status": "Accepted"`.
4. Staples and validates the ticket with `xcrun stapler staple` and
   `xcrun stapler validate` (`STAPLER_TIMEOUT_S` each).
5. Confirms Gatekeeper acceptance with `spctl -a -vv -t exec` (`SPCTL_TIMEOUT_S`).
6. Re-archives the stapled bundle with `ditto`, computes its SHA-256 hex digest,
   atomically replaces `out_zip`, removes the staging folder even on `BaseException`,
   and returns `NotarizeResult(zip_path, sha256, submission_id)`.

Credentials live only in the macOS login Keychain via
`xcrun notarytool store-credentials`. Tool failure messages are scrubbed through
`swgate_signing.redact` and never include `keychain_profile`, signing identities, or
home directory paths.

## Setting up a Developer ID identity

What a machine needs before `secure_timestamp=True` and `sa_notarize` can produce a bundle
others can open. In order:

1. A **Developer ID Application** certificate, created by the team's Account Holder (in
   Xcode, or on developer.apple.com from a Keychain Access certificate request).
2. The request's private key and the certificate in the **login** keychain, together.
3. Apple's **Developer ID G2** (and G1) intermediates in `login`, without which the
   certificate reads "not trusted".
4. `security find-identity -v -p codesigning` listing the `Developer ID Application` line.
5. A `.p12` backup of certificate and key, outside every repository.
6. Notarization credentials stored with `xcrun notarytool store-credentials`, checked with
   `xcrun notarytool history --keychain-profile <profile>`.
7. A release signing setting naming that identity, outside every checkout, passed with
   `--signing-config`; the default `signing.toml` stays on the development identity.

## Safety properties

- The signing identity is never printed: codesign's output is redacted with
  `swgate_signing.redact` before it reaches a `BuildFailed` message.
- Every tool call is bounded (`SWIFT_TIMEOUT_S`, `CODESIGN_TIMEOUT_S` and `GIT_TIMEOUT_S`
  in `src/app_bundle.py`) and runs with `LC_ALL=C`, since git's "not a git repository" is
  read as text. git's environment, its bound and the reading of that message are
  swift_gate's (`git_environment`, `GIT_TIMEOUT_SECONDS` and `is_not_a_repository` in its
  `swgate_signing`), so the two libraries' git checks cannot drift apart.
- No step follows a link it did not expect: `make_private` opens each level without
  following one, `assemble` refuses a bundle that already exists and refuses symlink
  resources (at the root or anywhere inside a directory resource). `assemble` makes
  its output folder absolute and resolves it before writing, and returns the bundle in
  that resolved folder, so every caller signs where it built.
- Nothing is signed in an output folder another user could swap a bundle into:
  `require_signable_folder` makes the folder absolute against the process's working
  folder and resolves every link in it once, then judges every folder from `/` down to
  it without following a link, much as OpenSSH judges a secure path, except that a
  sticky folder above it may be writable by others. Each must be a real folder, not a
  link; the output folder must be the user's own and must not let group or others write
  it (the refusal names the mode and `chmod go-w`); a folder above it may be the user's
  or root's, and writable by others only when sticky, as `/tmp` is (on macOS `/private/tmp`, which the resolve reaches
  through the `/tmp` link). Anything that cannot be resolved or read is refused too.
  `sign_bundle` then hands codesign the bundle in that resolved folder, so a link
  swapped after the check, or a relative path codesign would read from the entry
  script's folder, cannot redirect it; a relative entitlements path is made absolute the
  same way. Folders are judged as found and never chmodded.
  POSIX ACLs are not read, so both directions of ACL-only permissions are outside the
  mode-bit check: a folder open to the user only through its group is refused (for
  example `/Applications`, root:admin 0775, or a group-writable external volume root),
  and an ACL granting write access to another user on a `0700` folder is not detected
  by mode bits alone. Choose a private folder without write-granting ACLs.
- `codesign`, `sips` and `iconutil` run from `/usr/bin`, never from whichever copy comes
  first on `PATH`: `app_icon` names `sips` and `iconutil` by that path in its argv, and
  `real_host`'s runner pins a bare `codesign` there, so a caller's argv and every fake
  still name it bare. `swift` and `git` stay `PATH` lookups. A caller with a runner of
  its own (listensmith's relay) pins `codesign` itself or not at all.
- `ditto` and `xcrun` (`/usr/bin`) and `spctl` (`/usr/sbin`) are likewise pinned in
  `SYSTEM_TOOLS` and run under `system_tool_environment` when invoked through
  `real_host`.

## Where an app lives: app_location

An app installs into an Applications folder (macOS keeps an app record, and so a Login
Items row, only for an app under one), while everything else it keeps stays in its data
folder.

| Function | What it does | What it refuses |
| --- | --- | --- |
| `require_app_folder` | Makes the app folder when missing (mode `0o755`, never chmods an existing folder) and returns it once it and its ancestors are safe to swap into. | Raises `Refused` when the folder cannot be created or read, is a link or file rather than a folder, belongs to another user, lets group or others write it, has an unsafe ancestor directory, or sits on a different volume than the data folder. |
| `register` | Runs `lsregister -f` on a bundle, bounded by `LSREGISTER_TIMEOUT_S`, so its LaunchServices app record exists at once. | Nothing; a nonzero exit, timeout, or missing binary prints a warning to `host.err` because macOS registers the bundle again at its next launch. |
| `unregister` | Runs `lsregister -u` on a bundle before the bundle is removed. | Nothing; a failure prints a warning to `host.err` because its record stays until macOS prunes it. |
| `agent_plists` | Lists every `*.plist` in a LaunchAgents folder sorted, followed by each unique caller-supplied `own` plist that exists. | Nothing; a missing LaunchAgents folder returns only existing `own` plists, while an unreadable folder propagates `PermissionError`. |
| `agents_naming` | Returns the labels of agents whose `Program` or `ProgramArguments[0]` lies inside a bundle (compared by inode via `same_entry` and normalized realpath, so symlinked or case-variant paths match while `Foo.app2` does not match `Foo.app`), and a second list of unreadable plist file names. | Nothing; unreadable or non-dict plists are reported in the second list rather than skipped. |
| `retire_legacy` | Unregisters an earlier copy in the data folder, renames it to `.old-<pid>-<name>`, and deletes it, returning `Retirement(RETIRED)` or `Retirement(ABSENT)`. | Returns `Retirement(KEPT, reason)` without deleting when the path is a link, its `CFBundleIdentifier` is missing or belongs to another app, any readable agent plist names a program inside it, any agent plist cannot be read, or the rename fails. A failed delete after rename still returns `RETIRED` and warns that the next install's sweep removes the `.old-` folder. |
| `report_retirement` | Prints one line on `host.out` for a retired or kept copy, and stays silent when absent. | Nothing. |
| `legacy_reason` | Returns a status attention string describing why an earlier copy remains (or advising to run install again when nothing names it), or `None` when absent. | Nothing. |

An earlier copy of a launcher in the data folder is kept whenever any agent plist still
names a program inside it: a launcher's consumers bake its executable's path into their
agent plists, so the old copy must outlive those consumers until each is reinstalled. Any
agent plist that cannot be read keeps the copy as well, since what it names is unknown,
and retiring moves the bundle to `.old-<pid>-<name>` before deleting so a failure never
leaves half a bundle at the old path.

## Tests

`test_signed_app.py` folds the suites in `tests/` into one run. `tests/_app_fixtures.py`
holds the fakes every signed app's suites build on: `FakeClock`, `FakeLaunchd`,
`FakeTools` (swift, codesign and git, scripted and logged), `IconTools` (inkscape, sips
and iconutil, each writing the output it names) and `make_host_kit`, a host on a
temporary home. One live test runs the real Inkscape, sips and iconutil on a two-line
SVG, in a temporary folder only, when all three are found; no other test reaches the
real codesign, launchctl, swift, git repository,
Music.app or home folder. From the repository root:

```bash
python signed_app/test_signed_app.py
```
