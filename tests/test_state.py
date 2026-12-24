"""Tests for the cpjson state-file adapter (rrr/state.py)."""

import hashlib
import json
import os
import tempfile
import unittest

from rrr.state import load_state, state_to_entries
from rrr.vfs import ListingError, build_vfs


def did(path):
    return hashlib.md5(path.encode()).hexdigest()


def dir_doc(msg_id, path, parent_path=None):
    return {
        "id": msg_id, "name": path.rsplit("/", 1)[-1], "size": 1,
        "kind": "directory",
        "parent_id": "root" if parent_path is None else did(parent_path),
        "directory_id": did(path),
        "dir_name": path.rsplit("/", 1)[-1],
    }


def file_doc(msg_id, name, size, parent_path=None, parent_id=None):
    return {
        "id": msg_id, "name": name, "size": size, "kind": "file",
        "parent_id": parent_id if parent_id is not None else (
            "root" if parent_path is None else did(parent_path)),
    }


def make_fs(docs, max_id=999):
    entries, issues, stats = state_to_entries(
        {"scan": {"max_id": max_id, "docs": docs}})
    fs = build_vfs(entries)
    for severity, message in issues:
        fs.issues.add(severity, message)
    return fs, entries, issues, stats


def issue_text(issues):
    return "\n".join(message for _sev, message in issues)


class PathReconstructionTest(unittest.TestCase):
    def test_nested_dirs_and_files(self):
        docs = [
            dir_doc(1, "2018"),
            dir_doc(2, "2018/Comp", "2018"),
            dir_doc(3, "2018/Comp/2nd", "2018/Comp"),
            file_doc(4, "1.mp4", 100, "2018/Comp/2nd"),
            file_doc(5, "root.txt", 5),
        ]
        fs, _e, issues, stats = make_fs(docs)
        self.assertIn("2018/Comp/2nd/1.mp4", fs.by_path)
        self.assertIn("root.txt", fs.by_path)
        self.assertEqual(fs.file_count, 2)
        self.assertEqual(stats["directories"], 3)
        self.assertEqual(issues, [])

    def test_empty_directory_kept(self):
        fs, _e, _i, _s = make_fs([dir_doc(1, "2018"),
                                   dir_doc(2, "2018/empty", "2018")])
        node = fs.by_path["2018/empty"]
        self.assertTrue(node.is_dir)
        self.assertEqual(node.children, [])

    def test_duplicate_marker_newest_wins(self):
        docs = [dir_doc(1, "2018"), dir_doc(9, "2018")]
        fs, _e, issues, _s = make_fs(docs)
        self.assertEqual(fs.by_path["2018"].meta["TelegramMessageId"], 9)
        self.assertIn("duplicate directory marker", issue_text(issues))

    def test_parent_cycle_does_not_hang(self):
        a = dir_doc(1, "a", "b")
        b = dir_doc(2, "b", "a")
        fs, _e, issues, stats = make_fs([a, b])
        self.assertGreaterEqual(stats["orphans"], 1)
        self.assertIn("orphan", issue_text(issues))


class PartGroupingTest(unittest.TestCase):
    def test_dotted_parts_grouped(self):
        docs = [dir_doc(1, "2018"),
                file_doc(2, "big.mp4.part.001", 1000, "2018"),
                file_doc(3, "big.mp4.part.002", 500, "2018")]
        fs, _e, issues, stats = make_fs(docs)
        node = fs.by_path["2018/big.mp4"]
        self.assertEqual(node.size, 1500)
        self.assertEqual(node.meta["TelegramMessageIds"], [2, 3])
        self.assertEqual(len(node.meta["Parts"]), 2)
        self.assertEqual(stats["parts_grouped"], 2)
        self.assertEqual(issues, [])

    def test_legacy_parts_grouped(self):
        docs = [file_doc(2, "legacy.mkv.part001", 100),
                file_doc(3, "legacy.mkv.part002", 50)]
        fs, _e, _i, _s = make_fs(docs)
        self.assertEqual(fs.by_path["legacy.mkv"].size, 150)

    def test_gap_is_broken_but_browsable(self):
        docs = [file_doc(2, "b.mp4.part.001", 100),
                file_doc(3, "b.mp4.part.003", 50)]
        fs, _e, issues, stats = make_fs(docs)
        self.assertIn("b.mp4", fs.by_path)
        self.assertTrue(fs.by_path["b.mp4"].meta["BrokenPartSet"])
        self.assertEqual(stats["broken_part_sets"], 1)
        self.assertIn("missing part", issue_text(issues))

    def test_duplicated_part_number_is_broken(self):
        docs = [file_doc(2, "b.mp4.part.001", 100),
                file_doc(3, "b.mp4.part.001", 100),
                file_doc(4, "b.mp4.part.002", 50)]
        _fs, _e, issues, stats = make_fs(docs)
        self.assertEqual(stats["broken_part_sets"], 1)
        self.assertIn("duplicated part", issue_text(issues))


class DuplicateAndOrphanTest(unittest.TestCase):
    def test_duplicate_file_kept_with_suffix(self):
        docs = [dir_doc(1, "2018"),
                file_doc(2, "notes.txt", 10, "2018"),
                file_doc(3, "notes.txt", 10, "2018")]
        fs, _e, issues, stats = make_fs(docs)
        self.assertIn("2018/notes.txt", fs.by_path)
        self.assertIn("2018/notes.txt [dup 3]", fs.by_path)
        self.assertEqual(stats["duplicates"], 1)
        self.assertIn("duplicate file", issue_text(issues))

    def test_orphan_file_under_orphans(self):
        docs = [file_doc(2, "lost.flac", 10, parent_id=did("gone"))]
        fs, _e, issues, stats = make_fs(docs)
        paths = [p for p in fs.by_path if p.endswith("lost.flac")]
        self.assertEqual(len(paths), 1)
        self.assertTrue(paths[0].startswith("[orphans]/"))
        self.assertEqual(stats["orphans"], 1)
        self.assertIn("orphan file", issue_text(issues))

    def test_orphan_dir_subtree_browsable(self):
        docs = [dir_doc(1, "lost/sub", "lost"),
                file_doc(2, "in.txt", 3, "lost/sub")]
        fs, _e, _i, _s = make_fs(docs)
        paths = [p for p in fs.by_path if p.endswith("in.txt")]
        self.assertEqual(len(paths), 1)
        self.assertIn("[orphans]/", paths[0])


class OverlayTest(unittest.TestCase):
    """directories/completed records overlay the stale scan cache."""

    def make(self, docs, directories=None, completed=None):
        state = {"scan": {"max_id": 999, "docs": docs},
                 "directories": directories or {},
                 "completed": completed or {}}
        entries, issues, stats = state_to_entries(state)
        fs = build_vfs(entries)
        return fs, issues, stats

    def test_current_run_uploads_visible(self):
        # Scan cache stops at the 2018 marker; the run then created a
        # subdir and uploaded into it.  Both must show via overlay.
        fs, issues, stats = self.make(
            [dir_doc(1, "2018")],
            directories={
                "2018": {"directory_id": did("2018"), "message_id": 1},
                "2018/New": {"directory_id": did("2018/New"),
                             "message_id": 50},
            },
            completed={
                "2018/New/fresh.mp4#1": {
                    "upload_name": "fresh.mp4", "size": 123,
                    "message_id": 51},
            })
        self.assertEqual(issues, [])
        self.assertEqual(stats["overlay_directories"], 1)
        self.assertEqual(stats["overlay_files"], 1)
        node = fs.by_path["2018/New/fresh.mp4"]
        self.assertEqual(node.size, 123)
        self.assertEqual(node.meta["TelegramMessageId"], 51)
        self.assertEqual(node.meta["Source"], "completed")
        self.assertEqual(fs.by_path["2018/New"].meta["Source"],
                         "directories")

    def test_already_scanned_records_not_duplicated(self):
        docs = [dir_doc(1, "2018"), file_doc(2, "a.txt", 7, "2018")]
        fs, issues, stats = self.make(
            docs,
            directories={"2018": {"directory_id": did("2018"),
                                  "message_id": 1}},
            completed={"2018/a.txt#1": {"upload_name": "a.txt",
                                        "size": 7, "message_id": 2}})
        self.assertEqual(issues, [])
        self.assertEqual(stats["overlay_directories"], 0)
        self.assertEqual(stats["overlay_files"], 0)
        self.assertEqual(fs.file_count, 1)
        self.assertEqual(stats["duplicates"], 0)

    def test_no_message_id_deduped_by_identity(self):
        docs = [dir_doc(1, "2018"), file_doc(2, "a.txt", 7, "2018")]
        fs, _i, stats = self.make(
            docs,
            directories={"2018": {"directory_id": did("2018"),
                                  "message_id": None}},
            completed={"2018/a.txt#1": {"upload_name": "a.txt",
                                        "size": 7, "message_id": None},
                       "2018/b.txt#1": {"upload_name": "b.txt",
                                        "size": 8, "message_id": None}})
        self.assertEqual(stats["overlay_directories"], 0)
        self.assertEqual(stats["overlay_files"], 1)
        self.assertIn("2018/b.txt", fs.by_path)
        self.assertEqual(stats["duplicates"], 0)

    def test_overlay_part_joins_scanned_part_set(self):
        docs = [dir_doc(1, "2018"),
                file_doc(2, "big.mp4.part.001", 1000, "2018")]
        fs, issues, _s = self.make(
            docs,
            completed={"2018/big.mp4#2": {
                "upload_name": "big.mp4.part.002", "size": 500,
                "message_id": 60}})
        node = fs.by_path["2018/big.mp4"]
        self.assertEqual(node.size, 1500)
        self.assertEqual(node.meta["TelegramMessageIds"], [2, 60])
        self.assertEqual(node.meta["Source"], "scan+completed")
        self.assertFalse(node.meta["BrokenPartSet"])
        self.assertEqual(issues, [])

    def test_hash_in_filename_and_malformed_records(self):
        fs, issues, stats = self.make(
            [dir_doc(1, "2018")],
            directories={"bad": "not-a-record"},
            completed={
                "2018/track #1.mp3#1": {
                    "upload_name": "track #1.mp3", "size": 9,
                    "message_id": 70},
                "broken": 42,
            })
        self.assertIn("2018/track #1.mp3", fs.by_path)
        self.assertEqual(stats["overlay_files"], 1)
        self.assertIn("malformed", issue_text(issues))


class NameAndInputTest(unittest.TestCase):
    def test_truncated_name_flagged(self):
        name = ("04_28_18_Jiyoung_Choi,_Yale_University_02_Debussy_"
                "Cello_Sonata_in.mp4")
        fs, _e, _i, _s = make_fs([file_doc(2, name, 10)])
        self.assertTrue(fs.by_path[name].meta["PossiblyTruncatedName"])

    def test_missing_scan_cache_rejected(self):
        with self.assertRaises(ListingError):
            state_to_entries({"completed": {}})
        with self.assertRaises(ListingError):
            state_to_entries([1, 2, 3])

    def test_unknown_kind_reported_not_fatal(self):
        docs = [{"id": 1, "name": "x", "size": 1, "kind": "sticker",
                 "parent_id": "root"}]
        _fs, _e, issues, _s = make_fs(docs)
        self.assertIn("unknown kind", issue_text(issues))

    def test_load_state_round_trip(self):
        state = {"scan": {"max_id": 42, "docs": [
            dir_doc(1, "2018"), file_doc(2, "a.txt", 7, "2018")]}}
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False) as handle:
            json.dump(state, handle)
            path = handle.name
        try:
            fs = load_state(path)
        finally:
            os.unlink(path)
        self.assertIn("2018/a.txt", fs.by_path)
        self.assertEqual(fs.state_stats["max_id"], 42)
        self.assertEqual(fs.total_bytes, 7)


if __name__ == "__main__":
    unittest.main()
