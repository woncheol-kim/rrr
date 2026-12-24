"""Command line entry point.

Browse an rclone lsjson snapshot::

    python3 -m rrr listing.json

or a cpjson.py state file's channel scan cache (tgbrowse mode)::

    python3 -m rrr --state cpjson_2018.state.json
    python3 -m rrr --state cpjson_2018.state.json --check
    python3 -m rrr --state cpjson_2018.state.json --dump-lsjson out.json
"""

from __future__ import annotations

import argparse
import curses
import json
import locale
import sys

from . import __version__
from .state import load_state, state_to_entries
from .ui import Screen
from .vfs import ListingError, load_listing


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="rrr",
        description=(
            "Browse an rclone lsjson snapshot, or a cpjson.py state "
            "file's Telegram channel scan cache, as a read-only virtual "
            "filesystem. rrr never touches the original files, the "
            "remote, or Telegram."
        ),
    )
    parser.add_argument(
        "listing",
        nargs="?",
        help="path to the JSON array produced by `rclone lsjson remote:path -R`",
    )
    parser.add_argument(
        "--state",
        metavar="STATE.json",
        help="browse a cpjson.py state file's scan cache instead of a "
             "listing (marker tree reconstructed from the cached scan)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="non-interactive: load the input, print tree/issue counts "
             "and the issue list, then exit (no curses UI)",
    )
    parser.add_argument(
        "--dump-lsjson",
        metavar="OUT.json",
        help="with --state: write the converted lsjson-style entries to "
             "OUT.json ('-' for stdout) and exit",
    )
    parser.add_argument(
        "--select",
        action="append",
        default=[],
        metavar="PATH",
        help="pre-select a virtual path (may be given more than once)",
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + __version__
    )
    return parser


def _print_check(fs):
    stats = getattr(fs, "state_stats", None)
    if stats:
        print("scan watermark max_id: {}".format(stats["max_id"]))
        print("scan docs: {}".format(stats["docs"]))
        print("state overlay (not in scan cache): {} directories, "
              "{} files".format(stats.get("overlay_directories", 0),
                                stats.get("overlay_files", 0)))
    print("directories: {}".format(fs.dir_count))
    print("files: {}".format(fs.file_count))
    print("total bytes: {}".format(fs.total_bytes))
    if stats:
        print("parts grouped: {}".format(stats["parts_grouped"]))
        print("duplicates: {}".format(stats["duplicates"]))
        print("orphans: {}".format(stats["orphans"]))
        print("broken part sets: {}".format(stats["broken_part_sets"]))
    print("issues: {} ({} errors, {} warnings, {} info)".format(
        fs.issues.total, fs.issues.errors, fs.issues.warnings,
        fs.issues.infos))
    for issue in fs.issues.items:
        print("  [{}] {}".format(issue.severity, issue.message))
    if fs.issues.omitted:
        print("  ... and {} more issue(s) not shown".format(fs.issues.omitted))


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)

    if bool(args.listing) == bool(args.state):
        parser.error("give exactly one of LISTING or --state STATE.json")
    if args.dump_lsjson and not args.state:
        parser.error("--dump-lsjson requires --state")

    try:
        if args.dump_lsjson:
            with open(args.state, "rb") as handle:
                state = json.loads(handle.read())
            entries, _issues, _stats = state_to_entries(state)
            text = json.dumps(entries, ensure_ascii=False, indent=1)
            if args.dump_lsjson == "-":
                print(text)
            else:
                with open(args.dump_lsjson, "w", encoding="utf-8") as handle:
                    handle.write(text + "\n")
                print("wrote {} entries to {}".format(
                    len(entries), args.dump_lsjson))
            return 0
        fs = load_state(args.state) if args.state else load_listing(args.listing)
    except ListingError as exc:
        print("rrr: {}".format(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print("rrr: {}".format(exc), file=sys.stderr)
        return 2

    if args.check:
        _print_check(fs)
        return 0

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(
            "rrr: an interactive terminal is required (run it directly, not "
            "through a pipe or redirection); use --check for a "
            "non-interactive summary",
            file=sys.stderr,
        )
        return 2

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass

    try:
        curses.wrapper(_run, fs, args.select)
    except KeyboardInterrupt:
        return 130
    except curses.error as exc:
        print("rrr: terminal error: {}".format(exc), file=sys.stderr)
        return 1
    return 0


def _run(stdscr, fs, preselect):
    screen = Screen(stdscr, fs)
    if preselect:
        added = screen.browser.select_paths(preselect)
        if added < len(preselect):
            screen.browser.message = "{} --select path(s) not found".format(
                len(preselect) - added
            )
    screen.run()


if __name__ == "__main__":
    sys.exit(main())
