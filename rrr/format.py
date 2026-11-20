"""Small formatting helpers shared by the parser and the TUI."""

from __future__ import annotations

import datetime as _dt
import re

_UNITS = ("B", "K", "M", "G", "T", "P", "E")

_TIME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})[T ]"
    r"(?P<time>\d{2}:\d{2}(?::\d{2})?)"
    r"(?:\.(?P<frac>\d+))?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?$"
)


def human_size(value, placeholder="-"):
    """Return a compact ls -lh style size for *value*.

    ``None`` (unknown) is rendered with *placeholder* so callers can decide
    between "-" and an ellipsis.
    """
    if value is None:
        return placeholder
    if isinstance(value, bool):
        return placeholder
    try:
        number = int(value)
    except (TypeError, ValueError):
        return placeholder
    if number < 0:
        return placeholder
    if number < 1024:
        return "{}B".format(number)

    amount = float(number)
    unit = 0
    while amount >= 1024.0 and unit < len(_UNITS) - 1:
        amount /= 1024.0
        unit += 1

    if amount < 10:
        text = "{:.1f}".format(amount)
    else:
        text = "{:.0f}".format(amount)
    if float(text) >= 1024.0 and unit + 1 < len(_UNITS):
        amount /= 1024.0
        unit += 1
        text = "{:.1f}".format(amount) if amount < 10 else "{:.0f}".format(amount)
    return text + _UNITS[unit]


def exact_size(value):
    """Return a byte count with thousands separators."""
    if value is None:
        return "?"
    try:
        return "{:,}".format(int(value))
    except (TypeError, ValueError):
        return "?"


def parse_time(value):
    """Parse an rclone ModTime string into an aware datetime (or None).

    rclone emits RFC 3339 timestamps, often with nanosecond fractions which
    older Python versions cannot feed to ``datetime.fromisoformat``.  The
    fallback trims fractions to microseconds.
    """
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None

    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return _dt.datetime.fromisoformat(candidate)
    except ValueError:
        pass

    match = _TIME_RE.match(text)
    if match is None:
        return None
    time_part = match.group("time")
    if len(time_part) == 5:
        time_part += ":00"
    frac = match.group("frac") or ""
    if frac:
        frac = "." + frac[:6].ljust(6, "0")
    tz = match.group("tz") or ""
    if tz == "Z":
        tz = "+00:00"
    elif tz and ":" not in tz:
        tz = tz[:3] + ":" + tz[3:]
    rebuilt = "{}T{}{}{}".format(match.group("date"), time_part, frac, tz)
    try:
        return _dt.datetime.fromisoformat(rebuilt)
    except ValueError:
        return None


def format_time(value, compact=False):
    """Format a datetime for the listing.

    ``compact`` produces an 11 character month/day clock string.  The
    datetime's own UTC offset is preserved (no implicit timezone conversion).
    """
    if value is None:
        return "-"
    try:
        if compact:
            return value.strftime("%m-%d %H:%M")
        return value.strftime("%Y-%m-%d %H:%M")
    except (AttributeError, ValueError):
        return "-"
