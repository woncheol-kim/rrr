"""Curses user interface for rrr."""

from __future__ import annotations

import curses
import json
import unicodedata

from . import format as fmt
from .app import Browser
from .format import exact_size, human_size
from .worker import SizeWorker


# ----------------------------------------------------------------------
# Width-aware text helpers (so CJK names do not break the columns)
# ----------------------------------------------------------------------
def _char_width(char):
    if unicodedata.combining(char):
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def _display_width(text):
    return sum(_char_width(char) for char in text)


def _display_name(name):
    """Make control characters harmless in a single terminal line."""
    if not name:
        return name
    out = []
    for char in name:
        if char in ("\n", "\r", "\t") or ord(char) < 32 or ord(char) == 127:
            out.append("?")
        else:
            out.append(char)
    return "".join(out)


def _clip(text, width):
    """Truncate to *width* terminal columns, adding an ellipsis."""
    if width <= 0:
        return ""
    if _display_width(text) <= width:
        return text
    if width == 1:
        return "\u2026"
    kept = []
    used = 0
    for char in text:
        char_width = _char_width(char)
        if used + char_width > width - 1:
            break
        kept.append(char)
        used += char_width
    return "".join(kept) + "\u2026"


def _clip_left(text, width):
    """Truncate from the left, keeping the informative tail of a path."""
    if width <= 0:
        return ""
    if _display_width(text) <= width:
        return text
    if width == 1:
        return "\u2026"
    kept = []
    used = 0
    for char in reversed(text):
        char_width = _char_width(char)
        if used + char_width > width - 1:
            break
        kept.append(char)
        used += char_width
    return "\u2026" + "".join(reversed(kept))


def _pad(text, width):
    gap = width - _display_width(text)
    if gap > 0:
        return text + " " * gap
    return text


class Overlay:
    """Simple scrollable text panel."""

    def __init__(self, title, lines):
        self.title = title
        self.lines = list(lines)
        self.scroll = 0

    def move(self, delta, page):
        maximum = max(0, len(self.lines) - max(1, page))
        self.scroll = max(0, min(maximum, self.scroll + delta))


class Screen:
    def __init__(self, stdscr, fs):
        self.scr = stdscr
        self.fs = fs
        self.browser = Browser(fs)
        self.worker = SizeWorker(fs)
        self.running = True
        self.dirty = True
        self.top = 0
        self.searching = False
        self.overlay = None
        self._color = False
        self._prompt_row = None
        self._prompt_x = 0
        self._page = 10
        if fs.issues.errors:
            self.browser.message = (
                "{} parse errors, {} warnings - press i for details".format(
                    fs.issues.errors, fs.issues.warnings
                )
            )
        elif fs.issues.total:
            self.browser.message = "{} parse issue(s) - press i for details".format(
                fs.issues.total
            )

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def run(self):
        self._init_colors()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        try:
            curses.set_escdelay(25)
        except (AttributeError, curses.error):
            pass
        self.scr.timeout(100)
        try:
            while self.running:
                if self.dirty:
                    self.draw()
                    self.dirty = False
                try:
                    key = self.scr.get_wch()
                except curses.error:
                    key = None
                except KeyboardInterrupt:
                    break
                if self.worker.poll():
                    self.browser.invalidate_stats()
                    self.dirty = True
                if key is not None:
                    self.handle(key)
        finally:
            self.worker.stop()

    def _init_colors(self):
        if not curses.has_colors():
            return
        background = curses.COLOR_BLACK
        try:
            curses.start_color()
            try:
                curses.use_default_colors()
                background = -1
            except (AttributeError, curses.error):
                pass
            for pair, foreground in (
                (1, curses.COLOR_CYAN),
                (2, curses.COLOR_YELLOW),
                (3, curses.COLOR_CYAN),
                (4, curses.COLOR_RED),
                (5, curses.COLOR_MAGENTA),
                (6, curses.COLOR_GREEN),
            ):
                curses.init_pair(pair, foreground, background)
            self._color = True
        except curses.error:
            self._color = False

    # ------------------------------------------------------------------
    # Input dispatch
    # ------------------------------------------------------------------
    def handle(self, key):
        self.browser.message = ""
        if self.overlay is not None:
            self._handle_overlay(key)
            self.dirty = True
            return
        if self.searching:
            self._handle_search(key)
            self.dirty = True
            return
        self._handle_browse(key)

    def _handle_browse(self, key):
        browser = self.browser
        if key == curses.KEY_RESIZE:
            self._resize()
            return
        if isinstance(key, int):
            if key == curses.KEY_UP:
                browser.move(-1)
            elif key == curses.KEY_DOWN:
                browser.move(1)
            elif key in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 8, 127):
                browser.go_parent()
            elif key in (curses.KEY_RIGHT, curses.KEY_ENTER, 10, 13):
                self._enter()
            elif key == curses.KEY_HOME:
                browser.home()
            elif key == curses.KEY_END:
                browser.end()
            elif key == curses.KEY_PPAGE:
                browser.move_page(-1, self._page)
            elif key == curses.KEY_NPAGE:
                browser.move_page(1, self._page)
            elif key == 21:
                browser.move_half_page(-1, self._page)
            elif key == 4:
                browser.move_half_page(1, self._page)
            elif key == 2:
                browser.move_page(-1, self._page)
            elif key == 6:
                browser.move_page(1, self._page)
            elif key == 27:
                if not browser.clear_filter():
                    browser.message = "Nothing to clear"
            else:
                return
            self.dirty = True
            return

        if key in ("j",):
            browser.move(1)
        elif key in ("k",):
            browser.move(-1)
        elif key in ("h", "\x7f", "\x08"):
            browser.go_parent()
        elif key in ("l", "\n", "\r"):
            self._enter()
        elif key == "g":
            browser.home()
        elif key == "G":
            browser.end()
        elif key == "\x15":
            browser.move_half_page(-1, self._page)
        elif key == "\x04":
            browser.move_half_page(1, self._page)
        elif key == "\x02":
            browser.move_page(-1, self._page)
        elif key == "\x06":
            browser.move_page(1, self._page)
        elif key == " ":
            browser.toggle_selection()
        elif key == "/":
            self._start_search()
        elif key == "n":
            browser.next_match(1)
        elif key == "N":
            browser.next_match(-1)
        elif key == "\x1b":
            if not browser.clear_filter():
                browser.message = "Nothing to clear"
        elif key == "c":
            if browser.clear_selection():
                browser.message = "Selection cleared"
        elif key == "~":
            browser.go_root()
        elif key == "?":
            self._open_help()
        elif key == "i":
            self._open_issues()
        elif key == "q":
            self.running = False
        else:
            return
        self.dirty = True

    def _handle_search(self, key):
        browser = self.browser
        if key == curses.KEY_RESIZE:
            self._resize()
            return
        if isinstance(key, int):
            if key in (curses.KEY_BACKSPACE, curses.KEY_DC, 8, 127):
                browser.set_query(browser.query[:-1])
            elif key in (curses.KEY_ENTER, 10, 13):
                browser.confirm_search()
                self.searching = False
            elif key == 27:
                browser.cancel_search()
                self.searching = False
            elif key == curses.KEY_UP:
                browser.move(-1)
            elif key == curses.KEY_DOWN:
                browser.move(1)
            else:
                return
            return

        if key == "\x1b":
            browser.cancel_search()
            self.searching = False
        elif key in ("\n", "\r"):
            browser.confirm_search()
            self.searching = False
        elif key == "\t":
            scope = "global" if browser.scope == "dir" else "dir"
            browser.set_scope(scope)
        elif key in ("\x7f", "\x08"):
            browser.set_query(browser.query[:-1])
        elif key == "\x15":
            browser.set_query("")
        elif key == "\x03":
            browser.cancel_search()
            self.searching = False
        elif len(key) == 1 and key.isprintable():
            browser.set_query(browser.query + key)

    def _handle_overlay(self, key):
        overlay = self.overlay
        if key == curses.KEY_RESIZE:
            self._resize()
            return
        height = max(1, self._overlay_content_height())
        if key in ("q", "\x1b"):
            self.overlay = None
            return
        if isinstance(key, int):
            if key in (curses.KEY_UP,):
                overlay.move(-1, height)
            elif key in (curses.KEY_DOWN,):
                overlay.move(1, height)
            elif key == curses.KEY_PPAGE:
                overlay.move(-height, height)
            elif key == curses.KEY_NPAGE:
                overlay.move(height, height)
            elif key == curses.KEY_HOME:
                overlay.scroll = 0
            elif key == curses.KEY_END:
                overlay.move(len(overlay.lines), height)
            elif key in (curses.KEY_ENTER, 10, 13, 27):
                self.overlay = None
            return
        if key == "j":
            overlay.move(1, height)
        elif key == "k":
            overlay.move(-1, height)
        elif key == "g":
            overlay.scroll = 0
        elif key == "G":
            overlay.move(len(overlay.lines), height)
        elif key in ("\n", "\r"):
            self.overlay = None

    def _overlay_content_height(self):
        return self._overlay_box()[4]

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _resize(self):
        try:
            self.scr.clear()
        except curses.error:
            pass
        self.dirty = True

    def _enter(self):
        result = self.browser.enter_selected()
        if result == "file":
            node = self.browser.selected_node()
            if node is not None:
                self._open_metadata(node)

    def _start_search(self):
        self.browser.begin_search()
        self.searching = True
        self.browser.message = ""

    def _open_help(self):
        lines = [
            "rrr is a read-only browser for an rclone lsjson snapshot.",
            "",
            "NAVIGATION",
            "  j / Down        move down             k / Up          move up",
            "  h / Left        parent directory      l / Right/Enter enter directory",
            "  Backspace       parent directory      ~               jump to virtual root",
            "  g / Home        first entry           G / End         last entry",
            "  C-d / C-u       half page down/up     C-f / C-b       full page down/up",
            "  PgDn / PgUp     full page down/up",
            "",
            "SEARCH",
            "  /               incremental search (filters the listing)",
            "  Tab             toggle current directory / entire snapshot search",
            "  Enter           keep the filter    Esc   clear it",
            "  n / N           next / previous match (uses the last search)",
            "",
            "SELECTION",
            "  Space           toggle selection and advance the cursor",
            "  c               clear all selections (they persist across dirs)",
            "",
            "OTHER",
            "  Enter on file   show the preserved JSON metadata for that entry",
            "  i               parser issues / snapshot details",
            "  ?               this help              q     quit",
        ]
        self.overlay = Overlay("rrr - help", lines)

    def _open_issues(self):
        fs = self.fs
        issues = fs.issues
        lines = [
            "source: {}".format(_display_name(fs.source)),
            "{} files, {} directories, {} ({} bytes total)".format(
                fs.file_count, fs.dir_count, human_size(fs.total_bytes), fs.total_bytes
            ),
            "{} issue(s): {} error(s), {} warning(s), {} notice(s)".format(
                issues.total, issues.errors, issues.warnings, issues.infos
            ),
            "",
        ]
        if not issues.items:
            lines.append("No parsing issues were recorded.")
        for issue in issues.items:
            lines.append("[{}] {}".format(issue.severity.upper(), issue.message))
        if issues.omitted:
            lines.append(
                "... {} further issue(s) were not stored to keep memory bounded".format(
                    issues.omitted
                )
            )
        self.overlay = Overlay("rrr - snapshot issues", lines)

    def _open_metadata(self, node):
        lines = [
            "virtual path: {}".format(_display_name("/" + node.path)),
            "type: {}".format("directory" if node.is_dir else "file"),
            "size: {} ({} bytes)".format(human_size(node.size), exact_size(node.size)),
        ]
        if node.is_dir:
            lines.append(
                "recursive size: {}".format(
                    human_size(node.dir_size, placeholder="not calculated yet")
                )
            )
        lines.append("modified: {}".format(fmt.format_time(node.modtime)))
        lines.append("mime: {}".format(_display_name(node.mime or "unknown")))
        if node.synthetic:
            lines.append("note: implicit directory created from a descendant path")
        lines.append("")
        lines.append("preserved rclone metadata:")
        try:
            dumped = json.dumps(node.meta, indent=2, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            dumped = repr(node.meta)
        lines.extend(dumped.splitlines())
        self.overlay = Overlay("rrr - metadata", lines)

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------
    def draw(self):
        scr = self.scr
        try:
            scr.erase()
            height, width = scr.getmaxyx()
        except curses.error:
            return
        if height < 3 or width < 20:
            self._draw_tiny(height, width)
            self._prompt_row = None
            try:
                curses.curs_set(0)
                scr.refresh()
            except curses.error:
                pass
            return

        info_height = 1 if height >= 9 else 0
        hint_height = 1 if height >= 6 else 0
        list_height = height - 1 - info_height - hint_height - 1
        if list_height < 1:
            info_height = 0
            hint_height = 0
            list_height = height - 2
        if list_height < 1:
            self._draw_tiny(height, width)
            try:
                scr.refresh()
            except curses.error:
                pass
            return

        items = self.browser.visible()
        self._page = list_height
        self._clamp_top(items, list_height)
        self._request_sizes(items, list_height)

        self._draw_header(items, width)
        self._draw_listing(items, list_height, width)

        row = 1 + list_height
        if info_height:
            self._draw_info(width, row)
            row += 1
        self._draw_status(width, row, items)
        row += 1

        self._prompt_row = None
        if self.searching and hint_height:
            self._draw_prompt(width, row)
        elif hint_height:
            self._draw_hints(width, row)
        elif self.searching:
            self._draw_prompt(width, height - 1)

        self._draw_overlay_if_any(height, width)
        self._place_cursor(height, width)
        try:
            scr.refresh()
        except curses.error:
            pass

    def _draw_tiny(self, height, width):
        if height < 1 or width < 1:
            return
        self._add(0, 0, _clip("rrr: terminal too small", max(1, width - 1)), 0)

    def _clamp_top(self, items, list_height):
        if not items:
            self.top = 0
            return
        cursor = self.browser.cursor
        if cursor < self.top:
            self.top = cursor
        if cursor >= self.top + list_height:
            self.top = cursor - list_height + 1
        maximum = max(0, len(items) - list_height)
        self.top = max(0, min(self.top, maximum))

    def _request_sizes(self, items, list_height):
        end = min(len(items), self.top + list_height)
        for node in items[self.top:end]:
            if node.is_dir and node.dir_size is None:
                self.worker.request(node)
        current = self.browser.selected_node()
        if current is not None and current.is_dir and current.dir_size is None:
            self.worker.request(current)
        for path in self.browser.selected:
            node = self.fs.by_path.get(path)
            if node is not None and node.is_dir and node.dir_size is None:
                self.worker.request(node)

    def _dir_attr(self):
        if self._color:
            return curses.color_pair(1) | curses.A_BOLD
        return curses.A_BOLD

    def _sel_attr(self):
        if self._color:
            return curses.color_pair(2) | curses.A_BOLD
        return curses.A_BOLD

    def _header_attr(self):
        if self._color:
            return curses.color_pair(3) | curses.A_BOLD
        return curses.A_BOLD

    def _info_attr(self):
        if self._color:
            return curses.color_pair(6)
        return curses.A_NORMAL

    def _prompt_attr(self):
        if self._color:
            return curses.color_pair(5) | curses.A_BOLD
        return curses.A_BOLD

    def _error_attr(self):
        if self._color:
            return curses.color_pair(4) | curses.A_BOLD
        return curses.A_BOLD

    def _draw_header(self, items, width):
        browser = self.browser
        if browser.global_view():
            title = ' search "{}"'.format(_clip(browser.query, 48))
            right = "{} match{}".format(
                len(items), "" if len(items) == 1 else "es"
            )
            if browser.global_truncated:
                right += " (truncated)"
            right += " "
            text = _clip(title, width - 1)
            if _display_width(text) + _display_width(right) <= width - 1:
                text = text + " " * (
                    width - 1 - _display_width(text) - _display_width(right)
                ) + right
        else:
            path = "/" if browser.cwd is self.fs.root else "/" + browser.cwd.path
            title = " " + _display_name(path)
            right = "{} item{} ".format(
                len(browser.cwd.children),
                "" if len(browser.cwd.children) == 1 else "s",
            )
            text = _clip_left(title, width - 1)
            if _display_width(text) + _display_width(right) <= width - 1:
                text = text + " " * (
                    width - 1 - _display_width(text) - _display_width(right)
                ) + right
        self._add(0, 0, _pad(text, width - 1), self._header_attr())

    def _draw_listing(self, items, list_height, width):
        if not items:
            if self.browser.filter_active:
                reason = "(no matching entries)"
            else:
                reason = "(empty directory)"
            self._add(1, 2, _clip(reason, width - 3), self._info_attr())
            return
        global_view = self.browser.global_view()
        for offset in range(list_height):
            index = self.top + offset
            if index >= len(items):
                break
            node = items[index]
            text, attr = self._row_text(
                node,
                index == self.browser.cursor,
                node.path in self.browser.selected,
                width,
                global_view,
            )
            self._add(1 + offset, 0, text, attr)

    def _row_text(self, node, is_cursor, is_selected, width, global_view):
        marker = "+ " if is_selected else "  "
        type_char = "d" if node.is_dir else "-"
        prefix = marker + type_char
        if width >= 44:
            prefix += " -"
        prefix += " " + self._size_text(node).rjust(8)
        date = self._date_text(node, width)
        if date:
            prefix += " " + date
        prefix += "  "

        name = _display_name(node.path if global_view else node.name)
        if node.is_dir:
            name += "/"
        available = width - 1 - _display_width(prefix)
        if available < 1:
            text = _clip(prefix + name, width - 1)
        else:
            text = prefix + _clip(name, available)
        text = _pad(text, width - 1)

        if is_cursor:
            attr = curses.A_REVERSE
        else:
            attr = curses.A_NORMAL
        if is_selected:
            attr |= self._sel_attr()
        elif node.is_dir:
            attr |= self._dir_attr()
        return text, attr

    def _size_text(self, node):
        if node.is_dir:
            if node.dir_size is None:
                return "\u2026"
            return human_size(node.dir_size)
        return human_size(node.size)

    def _date_text(self, node, width):
        if width >= 74:
            date_width = 16
            compact = False
        elif width >= 60:
            date_width = 11
            compact = True
        else:
            return ""
        if node.modtime is None:
            return "-".ljust(date_width)
        text = fmt.format_time(node.modtime, compact=compact)
        return _clip(text, date_width).ljust(date_width)

    def _draw_info(self, width, row):
        node = self.browser.selected_node()
        if node is None:
            text = ""
        else:
            bits = [_display_name(node.name) or "/"]
            bits.append("dir" if node.is_dir else "file")
            if node.is_dir:
                if node.dir_size is None:
                    bits.append("size \u2026")
                else:
                    bits.append(human_size(node.dir_size))
            else:
                bits.append(human_size(node.size))
            if node.synthetic:
                bits.append("implicit")
            if node.modtime is not None:
                bits.append(fmt.format_time(node.modtime))
            if node.mime:
                bits.append(_display_name(node.mime))
            if node.path in self.browser.selected:
                bits.append("SELECTED")
            text = "  ".join(bits)
        self._add(row, 0, _pad(_clip(text, width - 1), width - 1), self._info_attr())

    def _draw_status(self, width, row, items):
        browser = self.browser
        if browser.message:
            text = _pad(_clip(" " + browser.message, width - 1), width - 1)
            self._add(row, 0, text, self._error_attr())
            return

        position = "{}/{}".format(
            (browser.cursor + 1) if items else 0, len(items)
        )
        stats = browser.stats()
        if stats.total_entries:
            size = "\u2026" if stats.pending else human_size(stats.size)
            selection = "sel {} ({}f {}d) {}".format(
                stats.total_entries, stats.files, stats.dirs, size
            )
        else:
            selection = "sel 0"
        left = " {}  {} ".format(position, selection)
        if browser.filter_active and browser.query:
            left += ' filter "{}" '.format(_clip(browser.query, 24))
            if browser.scope == "global":
                left += "[all] "
        right = "{:,} files  {} snapshot ".format(
            self.fs.file_count, human_size(self.fs.total_bytes)
        )
        if _display_width(left) + _display_width(right) <= width - 1:
            text = left + " " * (
                width - 1 - _display_width(left) - _display_width(right)
            ) + right
        else:
            text = _clip(left, width - 1)
        self._add(row, 0, _pad(text, width - 1), curses.A_REVERSE)

    def _draw_hints(self, width, row):
        hints = (
            " j/k move  h/l parent/enter  space select  / find  n/N  "
            "i issues  ? help  q quit"
        )
        self._add(row, 0, _pad(_clip(hints, width - 1), width - 1), curses.A_DIM)

    def _draw_prompt(self, width, row):
        browser = self.browser
        scope = "[all]" if browser.scope == "global" else "[dir]"
        text = "/{}{}  tab scope  enter keep  esc clear".format(
            browser.query, "  " + scope
        )
        self._prompt_row = row
        self._prompt_x = min(_display_width("/" + browser.query), max(0, width - 2))
        self._add(row, 0, _pad(_clip(text, width - 1), width - 1), self._prompt_attr())

    def _draw_overlay_if_any(self, height, width):
        overlay = self.overlay
        if overlay is None:
            return
        box_width, box_height, top, left, content_height = self._overlay_box()
        overlay.move(0, content_height)
        inner = max(1, box_width - 4)

        top_border = "+-" + _clip(overlay.title, max(0, box_width - 4)) + " "
        top_border = top_border + "-" * max(0, box_width - _display_width(top_border) - 1) + "+"
        self._add(top, left, _clip(top_border, box_width), self._header_attr())

        for offset in range(content_height):
            index = overlay.scroll + offset
            if index < len(overlay.lines):
                line = _clip(overlay.lines[index], inner)
            else:
                line = ""
            self._add(top + 1 + offset, left, "|", self._header_attr())
            self._add(
                top + 1 + offset,
                left + 2,
                _pad(line, inner),
                curses.A_NORMAL,
            )
            self._add(
                top + 1 + offset,
                left + box_width - 1,
                "|",
                self._header_attr(),
            )

        end = min(len(overlay.lines), overlay.scroll + content_height)
        footer = " Esc/q close  j/k scroll  {}/{} ".format(
            end, len(overlay.lines)
        )
        bottom = "+" + _clip(footer, max(0, box_width - 2))
        bottom += "-" * max(0, box_width - _display_width(bottom) - 1) + "+"
        self._add(top + box_height - 1, left, _clip(bottom, box_width), self._header_attr())

    def _overlay_box(self):
        height, width = self.scr.getmaxyx()
        box_height = max(5, min(height - 2, 24))
        box_width = max(20, min(width - 4, 100))
        top = max(0, (height - box_height) // 2)
        left = max(0, (width - box_width) // 2)
        return box_width, box_height, top, left, max(1, box_height - 2)

    def _place_cursor(self, height, width):
        try:
            if self.searching and self._prompt_row is not None:
                row = min(max(0, self._prompt_row), height - 1)
                column = min(max(0, self._prompt_x), max(0, width - 2))
                self.scr.move(row, column)
                curses.curs_set(1)
            else:
                curses.curs_set(0)
        except curses.error:
            pass

    def _add(self, row, column, text, attr=0):
        if not text:
            return
        try:
            height, width = self.scr.getmaxyx()
        except curses.error:
            return
        if row < 0 or row >= height or column < 0 or column >= width - 1:
            return
        try:
            self.scr.addnstr(row, column, text, width - 1 - column, attr)
        except (curses.error, UnicodeError):
            pass

