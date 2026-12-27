"""page_app_kit: check a page app manifest, and install or remove its signed Dock app.

The kit knows no client. A client ships one JSON manifest (read by `pak_manifest` under
``src/``) naming its app, its icons, its web root and the actions its page may ask for;
the kit's Swift app (``app/``) shows the page and runs those actions, and this CLI checks
the manifest and builds, signs and installs the app (`pak_install`). See
``page_app_kit.md``.

Two ways in: a client's own entry script calls `main`, naming its manifest and itself;
run directly, `direct_main` takes both as the named options ``--manifest`` and
``--entry``. Importing this module puts ``src/`` on ``sys.path``, and the sibling
libraries the kit imports (``help_formatter``, ``stdio_utf8`` and ``signed_app``), each
at one fixed place: a folder of its own name directly under the project root, beside the
kit's own folder.

Entry point assumptions: run as a script, or imported by a client's entry script; the
real host is made from the entry script only for the two app modes.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

#: The kit's modules' folder, beside this file.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
#: Each sibling library the kit imports: its folder below the project root, and its module.
_LIBRARIES: Final = (
    ("help_formatter", "help_formatter"),
    ("stdio_utf8", "stdio_utf8"),
    ("signed_app", "signed_app"),
)
sys.path.insert(0, str(SRC_DIR))
# Each library at one fixed place: directly under the project root, which is this file's
# grandparent. Appended, so none can shadow the standard library. Deliberately not a
# search up the ancestors: with a folder missing, a search would reach past the clone and
# import whatever same-named folder it found above it; a fixed path fails at the import.
sys.path += [
    str(Path(__file__).resolve().parents[1] / folder_name)
    for folder_name, _module in _LIBRARIES
]

# The imports below follow the sys.path bootstrap above.
import help_formatter  # noqa: E402
import stdio_utf8  # noqa: E402

import pak_install  # noqa: E402
import pak_quick_action  # noqa: E402
from app_host import Host  # noqa: E402 - on sys.path once pak_install imports signed_app
from pak_homebrew import DEFAULT_ROOT_REL  # noqa: E402
from pak_manifest import Manifest, ManifestError, describe, load_manifest  # noqa: E402

#: Every --mode, in the order --help lists them.
CHECK_MANIFEST: Final = "check-manifest"
INSTALL_APP: Final = "install-app"
UNINSTALL_APP: Final = "uninstall-app"
INSTALL_QUICK_ACTION: Final = "install-quick-action"
UNINSTALL_QUICK_ACTION: Final = "uninstall-quick-action"
MODES: Final = (
    CHECK_MANIFEST,
    INSTALL_APP,
    UNINSTALL_APP,
    INSTALL_QUICK_ACTION,
    UNINSTALL_QUICK_ACTION,
)
#: The signing setting install-app reads unless told otherwise: signed_app's and
#: swift_gate's own, outside every checkout. ``~/`` is the home the CLI runs for.
DEFAULT_SIGNING_CONFIG: Final = "~/.config/swift_gate/signing.toml"
_HOME_PREFIX: Final = "~/"
#: The exit codes: done, a step failed, refused or could not run.
EXIT_DONE: Final = 0
EXIT_REFUSED: Final = 2

#: Where the parser records which options were typed, as opposed to left at a default.
_GIVEN: Final = "given_options"

_EPILOG: Final = """\
modes:
  check-manifest  load and validate the manifest, and print what it declares
  install-app     build, sign and install the manifest's Dock app into
                  ~/Applications/<display_name>.app, baking in --python;
                  refused from a linked worktree unless --dry-bundle is given
  uninstall-app   remove the Dock app, only if the kit made it
  install-quick-action    install the manifest's Finder Quick Action workflow into
                          ~/Library/Services/<title>.workflow
  uninstall-quick-action  remove the Finder Quick Action, only if the kit made it

exit codes: 0 done; 1 an app build, sign, install or removal step failed; 2 the
manifest or an install was refused, or a usage error.

Prerequisites: macOS and Python 3.12 or later. install-app also needs signed_app
beside the kit, Xcode's swift, and optionally a codesign identity in the signing
setting (falling back to ad-hoc signing '-' when absent), plus Inkscape only when no
prebuilt AppIcon.icns sits beside the icon SVG, or when regenerating it, and runs from
the repository's main checkout.
"""


class _StoreGiven(argparse.Action):
    """Store the value and note the option as typed, so a default is told from a choice."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[object] | None,
        option_string: str | None = None,
    ) -> None:
        """Set the value and add this option's name to the typed set."""
        setattr(namespace, self.dest, values)
        typed: frozenset[str] = getattr(namespace, _GIVEN, frozenset())
        setattr(namespace, _GIVEN, typed | {self.dest})


def build_parser(prog: str | None, *, direct: bool) -> argparse.ArgumentParser:
    """The CLI's parser, named *prog*; *direct* adds ``--manifest`` and ``--entry``."""
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Check a page app manifest, and install or remove its Dock app.",
        epilog=_EPILOG,
        formatter_class=help_formatter.RawNoneHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    if direct:
        parser.add_argument(
            "--manifest", required=True, type=Path, help="the client's manifest file"
        )
        parser.add_argument(
            "--entry",
            required=True,
            type=Path,
            help="the client's entry script; install-app refuses one in a linked worktree",
        )
    parser.add_argument(
        "--python",
        type=Path,
        help=(
            "install-app: the interpreter the app runs each action with, at or above "
            "the manifest's python_floor (this interpreter unless given)"
        ),
    )
    parser.add_argument(
        "--signing-config",
        default=DEFAULT_SIGNING_CONFIG,
        action=_StoreGiven,
        help="install-app: the signing setting naming the codesign identity",
    )
    parser.add_argument(
        "--dry-bundle",
        type=Path,
        help=(
            "install-app: build, sign and verify the app into this folder, and install "
            "nothing"
        ),
    )
    parser.add_argument(
        "--portable-formula",
        help=(
            "install-app: build a portable bundle that discovers this Homebrew formula "
            "at runtime (requires --dry-bundle)"
        ),
    )
    parser.add_argument(
        "--root-rel",
        default=DEFAULT_ROOT_REL,
        action=_StoreGiven,
        help=(
            "install-app: Homebrew formula-relative folder holding the manifest's ./ "
            "scripts (with --portable-formula)"
        ),
    )
    parser.add_argument(
        "--secure-timestamp",
        action="store_true",
        help=(
            "install-app: sign with Apple's secure timestamp (--timestamp); refused "
            "with ad-hoc signing"
        ),
    )
    parser.add_argument(
        "--notarize-profile",
        help=(
            "install-app: notarize, staple, verify, and zip the built bundle using "
            "this Keychain profile (requires --dry-bundle and --secure-timestamp)"
        ),
    )
    return parser


def check_options(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse, as a usage error, an install option given beside another mode."""
    typed: frozenset[str] = getattr(args, _GIVEN, frozenset())
    if args.mode == INSTALL_APP:
        if "root_rel" in typed and args.portable_formula is None:
            parser.error("--root-rel requires --portable-formula")
        return
    given = [
        name
        for name in ("python", "dry_bundle", "portable_formula", "notarize_profile")
        if getattr(args, name) is not None
    ]
    if args.secure_timestamp:
        given.append("secure_timestamp")
    given += [name for name in ("signing_config", "root_rel") if name in typed]
    for option in given:
        shown = "--" + option.replace("_", "-")
        parser.error(f"{shown} goes with --mode {INSTALL_APP} only")


def signing_config_path(text: str, home: Path) -> Path:
    """*text* as a path, a leading ``~/`` standing for *home*, the CLI's home."""
    if text.startswith(_HOME_PREFIX):
        return home / text.removeprefix(_HOME_PREFIX)
    return Path(text)


def main(
    argv: Sequence[str] | None = None,
    *,
    manifest: Path,
    entry: Path,
    home: Path | None = None,
    host: Host | None = None,
) -> int:
    """Run one --mode for the client *manifest* describes; the exit code.

    *entry* is the client's entry script, from which the real host is made. *home*
    (for the signing setting's ``~/``) and *host* default to the real ones; tests pass
    a temporary home and signed_app's scripted host.
    """
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser(None, direct=False)
    return _run(parser, parser.parse_args(argv), manifest, entry, home, host)


def direct_main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    host: Host | None = None,
) -> int:
    """`main`, run directly: the manifest and the entry come as named options."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser(None, direct=True)
    args = parser.parse_args(argv)
    return _run(parser, args, args.manifest, args.entry, home, host)


def _run(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    manifest_path: Path,
    entry: Path,
    home: Path | None,
    host: Host | None,
) -> int:
    """Check the options, load the manifest, and dispatch the mode."""
    check_options(parser, args)
    try:
        manifest = load_manifest(manifest_path)
    except ManifestError as error:
        print(f"manifest refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    if args.mode == CHECK_MANIFEST:
        print("\n".join(describe(manifest)))
        return EXIT_DONE
    make_host: Callable[[Path], Host] = pak_install.real_host_for
    chosen = host or make_host(entry)
    return _app_mode(args, manifest, chosen, home or chosen.home)


def _app_mode(
    args: argparse.Namespace, manifest: Manifest, host: Host, home: Path
) -> int:
    """install-app, uninstall-app, or quick-action modes on *host*."""
    if args.mode == UNINSTALL_APP:
        return pak_install.run_uninstall(manifest, host)
    if args.mode == INSTALL_QUICK_ACTION:
        return pak_quick_action.run_install_quick_action(manifest, host)
    if args.mode == UNINSTALL_QUICK_ACTION:
        return pak_quick_action.run_uninstall_quick_action(manifest, host)
    python = args.python or Path(sys.executable)
    return pak_install.run_install(
        manifest,
        python,
        signing_config_path(args.signing_config, home),
        host,
        dry_bundle=args.dry_bundle,
        portable_formula=args.portable_formula,
        root_rel=args.root_rel,
        secure_timestamp=args.secure_timestamp,
        notarize_profile=args.notarize_profile,
    )


if __name__ == "__main__":  # pragma: no cover - the CLI's direct entry point
    sys.exit(direct_main())
