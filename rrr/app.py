"""Navigation, search, and selection state (no curses imports here)."""

from __future__ import annotations

from .vfs import normalize_virtual_path, selection_stats

GLOBAL_SEARCH_LIMIT = 20000


class Browser:
    """State for browsing one :class:`~rrr.vfs.VirtualFS` snapshot."""

    def __init__(self, fs):
        self.fs = fs
        self.cwd = fs.root
        self.cursor = 0
        self.selected = set()
        self.message = ""

        self.query = ""
        self.last_query = ""
        self.scope = "dir"
        self.filter_active = False
        self.global_hits = []
        self.global_truncated = False

        self._cache_key = None
        self._cache = []
        self._stats_cache = None

    # ------------------------------------------------------------------
    # Listing
    # ------------------------------------------------------------------
    def global_view(self):
        return (
            self.scope == "global"
            and self.filter_active
            and bool(self.query)
        )

    def visible(self):
        """Entries currently shown in the main listing."""
        if self.global_view():
            return self.global_hits
        if self.filter_active and self.query:
            key = (self.cwd.path, self.query)
            if key != self._cache_key:
                needle = self.query.casefold()
                self._cache = [
                    child for child in self.cwd.children if needle in child.name_cf
                ]
                self._cache_key = key
            return self._cache
        return self.cwd.children

    def selected_node(self):
        items = self.visible()
        if not items:
            return None
        if 0 <= self.cursor < len(items):
            return items[self.cursor]
        self.cursor = max(0, len(items) - 1)
        return items[self.cursor]

    # ------------------------------------------------------------------
    # Cursor movement
    # ------------------------------------------------------------------
    def move(self, delta):
        items = self.visible()
        if not items:
            self.cursor = 0
            return
        self.cursor = max(0, min(len(items) - 1, self.cursor + delta))

    def move_page(self, pages, page_size):
        self.move(int(pages) * max(1, page_size))

    def move_half_page(self, pages, page_size):
        amount = max(1, max(1, page_size) // 2)
        self.move(int(pages) * amount)

    def home(self):
        self.cursor = 0

    def end(self):
        items = self.visible()
        self.cursor = max(0, len(items) - 1)

    # ------------------------------------------------------------------
    # Directory navigation
    # ------------------------------------------------------------------
    def enter(self, node):
        if not node.is_dir:
            return False
        self._reset_filter_view()
        self.cwd = node
        self.cursor = 0
        self.message = ""
        return True

    def enter_selected(self):
        node = self.selected_node()
        if node is None:
            return None
        if self.global_view():
            self.reveal(node)
            return "reveal"
        if node.is_dir:
            self.enter(node)
            return "enter"
        return "file"

    def reveal(self, node):
        """Jump to *node*'s containing directory and put the cursor on it."""
        if node is None or node is self.fs.root or node.parent is None:
            return False
        parent = node.parent
        self._reset_filter_view()
        self.cwd = parent
        index = node.sibling_index
        if index < 0 or index >= len(parent.children):
            index = 0
        self.cursor = index
        self.message = ""
        return True

    def go_parent(self):
        if self.global_view():
            self.clear_filter()
            return "clear"
        if self.cwd is self.fs.root:
            self.message = "Already at the virtual root"
            return None
        child = self.cwd
        parent = child.parent
        self._reset_filter_view()
        self.cwd = parent
        index = child.sibling_index
        if index < 0 or index >= len(parent.children):
            index = 0
        self.cursor = index
        self.message = ""
        return "parent"

    def go_root(self):
        if self.cwd is self.fs.root and not self.filter_active:
            self.cursor = 0
            return False
        self._reset_filter_view()
        self.cwd = self.fs.root
        self.cursor = 0
        self.message = ""
        return True

    # ------------------------------------------------------------------
    # Search / filtering
    # ------------------------------------------------------------------
    def begin_search(self):
        self.query = ""
        self.filter_active = False
        self.scope = "dir"
        self.global_hits = []
        self.global_truncated = False
        self._cache_key = None
        self._cache = []

    def set_query(self, text):
        self.query = text
        self.filter_active = bool(text)
        self._cache_key = None
        self._cache = []
        if self.scope == "global" and text:
            self._run_global_search()
        else:
            self.global_hits = []
            self.global_truncated = False
        self.cursor = 0

    def set_scope(self, scope):
        if scope not in ("dir", "global"):
            return
        self.scope = scope
        self._cache_key = None
        if scope == "global" and self.filter_active and self.query:
            self._run_global_search()
        else:
            self.global_hits = []
            self.global_truncated = False
        self.cursor = 0

    def confirm_search(self):
        if not self.query:
            self.cancel_search()
            return
        self.last_query = self.query
        self.filter_active = True

    def clear_filter(self):
        if not self.filter_active and not self.global_hits:
            return False
        if self.query:
            self.last_query = self.query
        self._reset_filter_view()
        items = self.visible()
        if items:
            self.cursor = max(0, min(self.cursor, len(items) - 1))
        else:
            self.cursor = 0
        return True

    def cancel_search(self):
        if self.query:
            self.last_query = self.query
        self._reset_filter_view()
        items = self.visible()
        self.cursor = max(0, min(self.cursor, len(items) - 1)) if items else 0

    def next_match(self, direction):
        items = self.visible()
        if not items:
            self.message = "No entries to search"
            return False
        query = self.query if self.filter_active else self.last_query
        if not query:
            self.message = "No active search (press / to search)"
            return False
        needle = query.casefold()
        count = len(items)
        global_view = self.global_view()
        for step in range(1, count + 1):
            index = (self.cursor + direction * step) % count
            node = items[index]
            haystack = node.path.casefold() if global_view else node.name_cf
            if needle in haystack:
                self.cursor = index
                self.message = ""
                return True
        self.message = "No match for {!r}".format(query)
        return False

    def _run_global_search(self):
        needle = self.query.casefold()
        hits = []
        self.global_truncated = False
        for node in self.fs.nodes:
            if needle in node.path.casefold():
                if len(hits) >= GLOBAL_SEARCH_LIMIT:
                    self.global_truncated = True
                    break
                hits.append(node)
        hits.sort(key=lambda item: item.path.casefold())
        self.global_hits = hits

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------
    def toggle_selection(self):
        items = self.visible()
        if not items:
            return False
        node = items[min(self.cursor, len(items) - 1)]
        if node.path in self.selected:
            self.selected.discard(node.path)
        else:
            self.selected.add(node.path)
        self._stats_cache = None
        if self.cursor < len(items) - 1:
            self.cursor += 1
        return True

    def clear_selection(self):
        if not self.selected:
            return False
        self.selected.clear()
        self._stats_cache = None
        return True

    def select_paths(self, paths):
        added = 0
        for path in paths:
            clean = normalize_virtual_path(path)
            if clean in self.fs.by_path and clean:
                self.selected.add(clean)
                added += 1
        if added:
            self._stats_cache = None
        return added

    def invalidate_stats(self):
        """Called when background size aggregation produced new results."""
        self._stats_cache = None

    def stats(self):
        if self._stats_cache is None:
            self._stats_cache = selection_stats(self.fs, self.selected)
        return self._stats_cache

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _reset_filter_view(self):
        self.query = ""
        self.filter_active = False
        self.global_hits = []
        self.global_truncated = False
        self._cache_key = None
        self._cache = []
