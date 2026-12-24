"""Adapter: cpjson.py state-file scan cache -> rrr virtual filesystem.

cpjson.py uploads files to a Telegram channel using tgfuse caption
metadata.  Its state JSON caches the channel scan as::

    {"scan": {"max_id": <message id watermark>,
              "docs": [{"id": <message id>, "name": ..., "size": ...,
                        "kind": "file" | "directory",
                        "parent_id": ...,
                        # directories also carry:
                        "directory_id": ..., "dir_name": ...},
                       ...]},
     ...}

Directory ids are MD5 of the destination path; the channel root's id
is the literal string ``"root"``.  This module reconstructs paths by
walking marker parent chains, groups split parts (``name.ext.part.001``
and the legacy ``name.ext.part001``) into one file entry, and feeds
rrr's :func:`rrr.vfs.build_vfs` with lsjson-style entries whose extra
fields (message ids, parent id, part list) are preserved as metadata,
so Enter-on-file shows them.

Nothing here touches Telegram: the tree is exactly as stale as the
scan cache in the state file (see ``scan.max_id``).
"""

from __future__ import annotations

import json
import re

from .vfs import ListingError, build_vfs

ROOT_DIRECTORY_ID = "root"
ORPHAN_DIR = "[orphans]"
# Telegram truncates long document names at about this length.
TRUNCATION_HINT_LEN = 69

_PART_RE = re.compile(r"^(?P<base>.+)\.part\.?(?P<num>\d{3})$")


class _Issues:
    """Adapter-side issue list, merged into the VFS issue viewer."""

    def __init__(self):
        self.items = []  # (severity, message)

    def add(self, severity, message):
        self.items.append((severity, message))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _part_info(name):
    """Return (base_name, part_number) or None for a split-part name."""
    match = _PART_RE.match(name or "")
    if not match:
        return None
    return match.group("base"), int(match.group("num"))


def state_to_entries(state):
    """Convert a decoded cpjson state dict to lsjson-style entries.

    Returns ``(entries, issues, stats)`` where ``issues`` is a list of
    ``(severity, message)`` tuples for the issue viewer and ``stats``
    is a dict of counts.  Raises :class:`ListingError` when the state
    has no usable scan cache at all.
    """
    if not isinstance(state, dict):
        raise ListingError(
            "expected a cpjson state JSON object, got {}".format(
                type(state).__name__))
    scan = state.get("scan")
    if not isinstance(scan, dict) or not isinstance(scan.get("docs"), list):
        raise ListingError(
            "no scan cache found: expected state['scan']['docs'] to be a "
            "list (run cpjson.py once so it scans the channel first)")
    docs = scan["docs"]
    issues = _Issues()
    stats = {
        "max_id": scan.get("max_id"),
        "docs": len(docs),
        "directories": 0,
        "files": 0,
        "parts_grouped": 0,
        "duplicates": 0,
        "orphans": 0,
        "broken_part_sets": 0,
    }

    # --- directory markers: newest message wins per directory_id ----
    dirs = {}  # directory_id -> doc
    for doc in docs:
        if not isinstance(doc, dict) or doc.get("kind") != "directory":
            continue
        did = doc.get("directory_id")
        if not isinstance(did, str) or not did or did == ROOT_DIRECTORY_ID:
            issues.add("warning",
                       "directory marker message {} has no usable "
                       "directory_id; ignored".format(doc.get("id")))
            continue
        previous = dirs.get(did)
        if previous is not None:
            issues.add(
                "warning",
                "duplicate directory marker for id {} (messages {} and "
                "{}); using the newer one".format(
                    did, previous.get("id"), doc.get("id")))
            if _is_int(previous.get("id")) and _is_int(doc.get("id")) \
                    and previous["id"] > doc["id"]:
                continue
        dirs[did] = doc
    stats["directories"] = len(dirs)

    # --- reconstruct directory paths via parent chains --------------
    dir_path = {ROOT_DIRECTORY_ID: ""}
    orphan_dirs = set()

    def resolve_dir(did, seen):
        """Path for a directory id, or None if it cannot be placed."""
        if did in dir_path:
            return dir_path[did]
        if did in seen:
            return None  # parent cycle
        doc = dirs.get(did)
        if doc is None:
            return None
        seen.add(did)
        parent_id = doc.get("parent_id")
        parent_path = resolve_dir(parent_id, seen) \
            if isinstance(parent_id, str) else None
        seen.discard(did)
        name = doc.get("dir_name") or doc.get("name") or did[:8]
        name = str(name).replace("/", "_") or did[:8]
        if parent_path is None:
            orphan_dirs.add(did)
            path = "{}/{}/{}".format(ORPHAN_DIR, did[:8], name)
        else:
            path = name if not parent_path else parent_path + "/" + name
        dir_path[did] = path
        return path

    for did in list(dirs):
        resolve_dir(did, set())
    for did in sorted(orphan_dirs):
        doc = dirs[did]
        issues.add(
            "warning",
            "orphan directory {!r} (id {}, message {}): parent {} has no "
            "marker; shown under {}/".format(
                doc.get("dir_name") or doc.get("name"), did,
                doc.get("id"), doc.get("parent_id"), ORPHAN_DIR))
    stats["orphans"] += len(orphan_dirs)

    entries = []
    used_paths = set()

    def unique_path(path, msg_id):
        """Disambiguate a duplicate path instead of dropping the entry."""
        if path not in used_paths:
            used_paths.add(path)
            return path, False
        stats["duplicates"] += 1
        candidate = "{} [dup {}]".format(path, msg_id)
        suffix = 2
        while candidate in used_paths:
            candidate = "{} [dup {} #{}]".format(path, msg_id, suffix)
            suffix += 1
        used_paths.add(candidate)
        return candidate, True

    # Directory entries first so files land in real (non-implicit) dirs.
    for did, doc in sorted(dirs.items(), key=lambda kv: dir_path[kv[0]]):
        path, dup = unique_path(dir_path[did], doc.get("id"))
        if dup:
            issues.add("warning",
                       "duplicate directory path {!r} (message {}); shown "
                       "as {!r}".format(dir_path[did], doc.get("id"), path))
        entries.append({
            "Path": path,
            "Name": path.rsplit("/", 1)[-1],
            "Size": -1,
            "IsDir": True,
            "MimeType": "inode/directory",
            "TelegramMessageId": doc.get("id"),
            "DirectoryId": did,
            "ParentId": doc.get("parent_id"),
            "Orphan": did in orphan_dirs,
        })

    # --- files: group split parts, flag duplicates/orphans ----------
    file_docs = [d for d in docs
                 if isinstance(d, dict) and d.get("kind") == "file"]
    for doc in docs:
        if not isinstance(doc, dict) or doc.get("kind") not in (
                "file", "directory"):
            issues.add("warning",
                       "scan doc with unknown kind {!r} (message {}); "
                       "ignored".format(
                           doc.get("kind") if isinstance(doc, dict) else doc,
                           doc.get("id") if isinstance(doc, dict) else "?"))

    groups = {}   # (parent_id, base_name) -> [doc, ...] for part sets
    singles = []
    for doc in file_docs:
        info = _part_info(doc.get("name") or "")
        if info is None:
            singles.append(doc)
        else:
            base, _num = info
            groups.setdefault((doc.get("parent_id"), base), []).append(doc)

    def parent_path_for(doc):
        parent_id = doc.get("parent_id")
        if parent_id == ROOT_DIRECTORY_ID:
            return ""
        if isinstance(parent_id, str) and parent_id in dir_path:
            return dir_path[parent_id]
        return None

    def add_file(doc, display_name, size, extra_meta):
        parent = parent_path_for(doc)
        orphan = parent is None
        if orphan:
            stats["orphans"] += 1
            parent = "{}/{}".format(
                ORPHAN_DIR, str(doc.get("parent_id"))[:8] or "unknown")
            issues.add(
                "warning",
                "orphan file {!r} (message {}): parent {} has no marker; "
                "shown under {}/".format(
                    display_name, doc.get("id"), doc.get("parent_id"),
                    ORPHAN_DIR))
        safe_name = str(display_name).replace("/", "_") or "(unnamed)"
        path = safe_name if not parent else parent + "/" + safe_name
        path, dup = unique_path(path, doc.get("id"))
        if dup:
            issues.add(
                "warning",
                "duplicate file {!r} (message {}, {} bytes) under parent "
                "{}; shown as {!r}".format(
                    display_name, doc.get("id"), size,
                    doc.get("parent_id"), path))
        meta = {
            "Path": path,
            "Name": path.rsplit("/", 1)[-1],
            "Size": size,
            "IsDir": False,
            "ParentId": doc.get("parent_id"),
            "Orphan": orphan,
        }
        meta.update(extra_meta)
        if len(str(display_name)) >= TRUNCATION_HINT_LEN:
            meta["PossiblyTruncatedName"] = True
        entries.append(meta)
        stats["files"] += 1

    for doc in singles:
        size = doc.get("size") if _is_int(doc.get("size")) else 0
        if not _is_int(doc.get("size")):
            issues.add("warning",
                       "file {!r} (message {}) has no usable size; "
                       "assuming 0".format(doc.get("name"), doc.get("id")))
        add_file(doc, doc.get("name") or "(unnamed)", size,
                 {"TelegramMessageId": doc.get("id")})

    for (parent_id, base), parts in sorted(
            groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        numbered = sorted(
            ((_part_info(p.get("name") or "")[1], p) for p in parts),
            key=lambda pair: (pair[0], pair[1].get("id") or 0))
        numbers = [num for num, _p in numbered]
        broken = []
        if len(set(numbers)) != len(numbers):
            broken.append("duplicated part number(s): {}".format(
                sorted({n for n in numbers if numbers.count(n) > 1})))
        expected = list(range(1, max(numbers) + 1)) if numbers else []
        missing = [n for n in expected if n not in set(numbers)]
        if missing:
            broken.append("missing part(s): {}".format(missing))
        total = sum(p.get("size") for _n, p in numbered
                    if _is_int(p.get("size")))
        if broken:
            stats["broken_part_sets"] += 1
            issues.add(
                "warning",
                "broken part set for {!r} under parent {}: {}".format(
                    base, parent_id, "; ".join(broken)))
        stats["parts_grouped"] += len(numbered)
        add_file(numbered[0][1], base, total, {
            "TelegramMessageIds": [p.get("id") for _n, p in numbered],
            "Parts": [
                {"part": num, "name": p.get("name"),
                 "size": p.get("size"), "message_id": p.get("id")}
                for num, p in numbered
            ],
            "BrokenPartSet": bool(broken),
        })

    return entries, issues.items, stats


def load_state(path):
    """Read a cpjson state file and build the virtual filesystem."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise ListingError("cannot read {!r}: {}".format(
            path, exc.strerror or exc))
    if not raw.strip():
        raise ListingError("{!r} is empty; expected a cpjson state file"
                           .format(path))
    try:
        state = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ListingError("invalid JSON in {!r}: {}".format(path, exc))
    entries, adapter_issues, stats = state_to_entries(state)
    fs = build_vfs(entries, source=path)
    for severity, message in adapter_issues:
        fs.issues.add(severity, message)
    fs.state_stats = stats
    return fs
