"""Parsing and the in-memory virtual filesystem.

Nothing in this module touches the real filesystem apart from reading the
snapshot file handed to :func:`load_listing`.
"""

from __future__ import annotations

import json
import math

from .format import parse_time

MAX_STORED_ISSUES = 200


class ListingError(Exception):
    """The snapshot is unreadable or structurally unusable."""


class Issue:
    __slots__ = ("severity", "message")

    def __init__(self, severity, message):
        self.severity = severity
        self.message = message

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Issue({!r}, {!r})".format(self.severity, self.message)


class Issues:
    """Collects parse problems, keeping memory bounded on huge snapshots."""

    def __init__(self):
        self.items = []
        self.total = 0
        self.omitted = 0
        self.errors = 0
        self.warnings = 0
        self.infos = 0

    def add(self, severity, message):
        self.total += 1
        if severity == "error":
            self.errors += 1
        elif severity == "warning":
            self.warnings += 1
        else:
            self.infos += 1
        if len(self.items) < MAX_STORED_ISSUES:
            self.items.append(Issue(severity, message))
        else:
            self.omitted += 1

    def __len__(self):
        return self.total


class Node:
    """A file or directory in the virtual tree."""

    __slots__ = (
        "name",
        "path",
        "name_cf",
        "is_dir",
        "size",
        "modtime",
        "mime",
        "meta",
        "parent",
        "children",
        "synthetic",
        "dir_size",
        "child_map",
        "sibling_index",
    )

    def __init__(
        self,
        name,
        path,
        is_dir,
        size=0,
        modtime=None,
        mime=None,
        meta=None,
        parent=None,
        synthetic=False,
    ):
        self.name = name
        self.path = path
        self.name_cf = name.casefold()
        self.is_dir = is_dir
        self.size = 0 if size is None else int(size)
        self.modtime = modtime
        self.mime = mime
        self.meta = meta
        self.parent = parent
        self.children = [] if is_dir else None
        self.synthetic = synthetic
        self.dir_size = None
        self.child_map = {} if is_dir else None
        self.sibling_index = -1

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Node({!r}, dir={})".format(self.path, self.is_dir)


class VirtualFS:
    """The reconstructed snapshot tree and its metadata."""

    def __init__(self, source="<memory>"):
        self.source = source
        self.issues = Issues()
        self.root = Node("", "", True)
        self.by_path = {"": self.root}
        self.nodes = []
        self.file_count = 0
        self.dir_count = 0
        self.total_bytes = 0
        self.implicit_dirs = 0
        self.inferred_types = 0

    def register(self, node):
        self.by_path[node.path] = node
        self.nodes.append(node)
        if node.is_dir:
            self.dir_count += 1

    def finalize(self):
        """Sort every directory and release build-only indexes."""
        stack = [self.root]
        while stack:
            node = stack.pop()
            if not node.is_dir:
                continue
            node.children.sort(key=_sort_key)
            for index, child in enumerate(node.children):
                child.sibling_index = index
                if child.is_dir:
                    stack.append(child)
            node.child_map = None

        if self.implicit_dirs:
            noun = "directory" if self.implicit_dirs == 1 else "directories"
            self.issues.add(
                "info",
                "created {} implicit {} for paths whose parent entries were missing".format(
                    self.implicit_dirs, noun
                ),
            )
        if self.inferred_types:
            noun = "entry" if self.inferred_types == 1 else "entries"
            self.issues.add(
                "info",
                "inferred file/directory type for {} {} without a usable IsDir field".format(
                    self.inferred_types, noun
                ),
            )


def _sort_key(node):
    return (0 if node.is_dir else 1, node.name_cf, node.name)


def _join(parent_path, name):
    return name if not parent_path else parent_path + "/" + name


def normalize_virtual_path(raw):
    """Normalize a user supplied virtual path; no warnings, no filesystem."""
    if not isinstance(raw, str):
        return ""
    parts = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def _components(raw, idx, fs):
    parts = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            else:
                fs.issues.add(
                    "warning",
                    "entry {}: path {!r} escapes the virtual root; '..' ignored".format(
                        idx, raw
                    ),
                )
            continue
        parts.append(part)
    return parts


def _resolve_is_dir(item, trailing_slash, idx, fs):
    value = item.get("IsDir")
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        fs.inferred_types += 1
        return bool(value)
    if value is not None:
        fs.issues.add(
            "warning",
            "entry {}: invalid IsDir value {!r}; inferring from MimeType/Path".format(
                idx, value
            ),
        )
    mime = item.get("MimeType")
    inferred = trailing_slash or (
        isinstance(mime, str) and mime.strip().lower() == "inode/directory"
    )
    fs.inferred_types += 1
    return inferred


def _parse_size(item, idx, path, is_dir, fs):
    if is_dir:
        return 0
    if "Size" not in item or item["Size"] is None:
        fs.issues.add(
            "warning", "entry {} ({!r}): missing Size; assuming 0 bytes".format(idx, path)
        )
        return 0
    raw = item["Size"]
    if isinstance(raw, bool):
        fs.issues.add(
            "warning", "entry {} ({!r}): invalid Size {!r}; assuming 0".format(idx, path, raw)
        )
        return 0
    if isinstance(raw, int):
        if raw < 0:
            fs.issues.add(
                "warning",
                "entry {} ({!r}): negative Size {}; assuming 0".format(idx, path, raw),
            )
            return 0
        return raw
    if isinstance(raw, float):
        if math.isnan(raw) or math.isinf(raw) or raw < 0:
            fs.issues.add(
                "warning", "entry {} ({!r}): invalid Size {!r}; assuming 0".format(idx, path, raw)
            )
            return 0
        return int(raw)
    if isinstance(raw, str):
        try:
            number = int(raw.strip())
        except ValueError:
            number = -1
        if number < 0:
            fs.issues.add(
                "warning",
                "entry {} ({!r}): invalid Size {!r}; assuming 0".format(idx, path, raw),
            )
            return 0
        return number
    fs.issues.add(
        "warning",
        "entry {} ({!r}): unsupported Size type {}; assuming 0".format(
            idx, path, type(raw).__name__
        ),
    )
    return 0


def _add_entry(fs, item, idx):
    issues = fs.issues
    if not isinstance(item, dict):
        issues.add(
            "warning",
            "entry {}: expected a JSON object, got {}; entry ignored".format(
                idx, type(item).__name__
            ),
        )
        return

    raw_path = item.get("Path")
    raw_name = item.get("Name")
    path_value = None
    if isinstance(raw_path, str) and raw_path.strip():
        path_value = raw_path
    elif raw_path is not None:
        issues.add(
            "warning",
            "entry {}: Path is not a usable string ({}); trying Name".format(
                idx, type(raw_path).__name__
            ),
        )
    if path_value is None:
        if isinstance(raw_name, str) and raw_name.strip():
            path_value = raw_name
            issues.add(
                "warning",
                "entry {}: missing Path; using Name {!r}".format(idx, raw_name),
            )
        else:
            issues.add(
                "warning",
                "entry {}: no usable Path or Name; entry ignored".format(idx),
            )
            return

    if "\x00" in path_value:
        issues.add(
            "warning",
            "entry {}: path contains a NUL character; entry ignored".format(idx),
        )
        return

    trailing_slash = isinstance(raw_path, str) and raw_path.endswith("/")
    is_dir = _resolve_is_dir(item, trailing_slash, idx, fs)
    comps = _components(path_value, idx, fs)
    if not comps:
        issues.add(
            "warning",
            "entry {}: path {!r} refers to the virtual root; entry ignored".format(
                idx, path_value
            ),
        )
        return

    full_path = "/".join(comps)
    mime = item.get("MimeType")
    if not isinstance(mime, str):
        mime = None
    size = _parse_size(item, idx, full_path, is_dir, fs)
    modtime = None
    if "ModTime" in item and item["ModTime"] is not None:
        modtime = parse_time(item["ModTime"])
        if modtime is None:
            issues.add(
                "warning",
                "entry {} ({!r}): could not parse ModTime {!r}".format(
                    idx, full_path, item["ModTime"]
                ),
            )

    existing = fs.by_path.get(full_path)
    if existing is not None:
        if existing.is_dir and is_dir:
            if existing.synthetic:
                existing.synthetic = False
                existing.modtime = modtime
                existing.mime = mime
                existing.meta = item
                if fs.implicit_dirs:
                    fs.implicit_dirs -= 1
            else:
                issues.add(
                    "warning",
                    "entry {}: duplicate directory path {!r}; ignored".format(idx, full_path),
                )
        else:
            issues.add(
                "warning",
                "entry {}: path {!r} already exists as a {}; conflicting entry ignored".format(
                    idx, full_path, "directory" if existing.is_dir else "file"
                ),
            )
        return

    parent = fs.root
    for component in comps[:-1]:
        child = parent.child_map.get(component)
        if child is None:
            child_path = _join(parent.path, component)
            child = Node(
                component,
                child_path,
                True,
                parent=parent,
                synthetic=True,
            )
            parent.children.append(child)
            parent.child_map[component] = child
            fs.register(child)
            fs.implicit_dirs += 1
        elif not child.is_dir:
            issues.add(
                "error",
                "entry {} ({!r}): {!r} is a file but a directory is required; entry ignored".format(
                    idx, full_path, component
                ),
            )
            return
        parent = child

    name = comps[-1]
    leaf_path = _join(parent.path, name)
    node = Node(
        name,
        leaf_path,
        is_dir,
        size=size,
        modtime=modtime,
        mime=mime,
        meta=item,
        parent=parent,
    )
    parent.children.append(node)
    parent.child_map[name] = node
    fs.register(node)
    if not is_dir:
        fs.file_count += 1
        fs.total_bytes += size


def build_vfs(data, source="<memory>"):
    """Build a virtual filesystem from decoded ``rclone lsjson`` data."""
    if isinstance(data, dict):
        raise ListingError(
            "expected a JSON array of rclone lsjson entries, but got a JSON "
            "object; use `rclone lsjson <remote> -R` without --stat or --header"
        )
    if not isinstance(data, list):
        raise ListingError(
            "expected a JSON array of rclone lsjson entries, but got {}".format(
                type(data).__name__
            )
        )
    fs = VirtualFS(source)
    for idx, item in enumerate(data):
        _add_entry(fs, item, idx)
    fs.finalize()
    return fs


def load_listing(path):
    """Read and validate a JSON snapshot file."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise ListingError("cannot read {!r}: {}".format(path, exc.strerror or exc))

    if not raw.strip():
        raise ListingError(
            "{!r} is empty; expected the JSON array produced by "
            "`rclone lsjson remote:path -R`".format(path)
        )
    try:
        data = json.loads(raw)
    except UnicodeDecodeError as exc:
        raise ListingError("{!r} is not valid UTF-8/UTF-16/UTF-32 JSON: {}".format(path, exc))
    except json.JSONDecodeError as exc:
        raise ListingError(
            "invalid JSON in {!r} at line {}, column {}: {}".format(
                path, exc.lineno, exc.colno, exc.msg
            )
        )
    return build_vfs(data, source=path)


def compute_dir_size(node):
    """Return a directory's recursive byte size, caching the result.

    Iterative post-order traversal keeps deep trees from exhausting the
    interpreter stack.
    """
    if not node.is_dir:
        return node.size
    if node.dir_size is not None:
        return node.dir_size

    stack = [(node, False)]
    while stack:
        current, visited = stack.pop()
        if current.dir_size is not None:
            continue
        if not visited:
            stack.append((current, True))
            for child in current.children:
                if child.is_dir and child.dir_size is None:
                    stack.append((child, False))
            continue
        total = 0
        for child in current.children:
            if child.is_dir:
                total += child.dir_size or 0
            else:
                total += child.size
        current.dir_size = total
    return node.dir_size


class SelectionStats:
    __slots__ = ("files", "dirs", "size", "pending")

    def __init__(self, files=0, dirs=0, size=0, pending=False):
        self.files = files
        self.dirs = dirs
        self.size = size
        self.pending = pending

    @property
    def total_entries(self):
        return self.files + self.dirs

    def __repr__(self):  # pragma: no cover - debugging aid
        return "SelectionStats(files={}, dirs={}, size={}, pending={})".format(
            self.files, self.dirs, self.size, self.pending
        )


def selection_stats(fs, selected_paths):
    """Aggregate selection statistics without double counting.

    Counts always reflect the exact entries the user marked.  Sizes skip any
    selected entry that also has a selected ancestor, since that ancestor's
    recursive size already covers it.
    """
    files = 0
    dirs = 0
    size = 0
    pending = False

    for path in selected_paths:
        node = fs.by_path.get(path)
        if node is None or node is fs.root:
            continue
        if node.is_dir:
            dirs += 1
        else:
            files += 1

        suppressed = False
        ancestor = node.parent
        while ancestor is not None and ancestor is not fs.root:
            if ancestor.path in selected_paths:
                suppressed = True
                break
            ancestor = ancestor.parent
        if suppressed:
            continue

        if node.is_dir:
            if node.dir_size is None:
                pending = True
            else:
                size += node.dir_size
        else:
            size += node.size

    return SelectionStats(files, dirs, size, pending)
