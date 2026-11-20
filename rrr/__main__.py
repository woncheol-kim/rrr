"""Command line entry point: ``python3 -m rrr listing.json``."""

from __future__ import annotations

import argparse
import curses
import locale
import sys

from . import __version__
from .ui import Screen
from .vfs import ListingError, load_listing


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="rrr",
        description=(
            "Browse an rclone lsjson snapshot as a read-only virtual "
            "filesystem. rrr never touches the original files or remote."
        ),
    )
    parser.add_argument(
        "listing",
        help="path to the JSON array produced by `rclone lsjson remote:path -R`",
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


def _run(stdscr, fs, preselect):
    screen = Screen(stdscr, fs)
    if preselect:
        added = screen.browser.select_paths(preselect)
        if added < len(preselect):
            screen.browser.message = "{} --select path(s) not found".format(
                len(preselect) - added
            )
    screen.run()


def main(argv=None):
    args = _build_parser().parse_args(argv)

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(
            "rrr: an interactive terminal is required (run it directly, not "
            "through a pipe or redirection)",
            file=sys.stderr,
        )
        return 2

    try:
        fs = load_listing(args.listing)
    except ListingError as exc:
        print("rrr: {}".format(exc), file=sys.stderr)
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


if __name__ == "__main__":
    sys.exit(main())
