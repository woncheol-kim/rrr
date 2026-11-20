import json
import os
import tempfile
import unittest

from rrr.vfs import ListingError, build_vfs, compute_dir_size, load_listing
from tests.helpers import dir_entry, file_entry


class ConstructionTests(unittest.TestCase):
    def test_implicit_directories_and_counts(self):
        fs = build_vfs(
            [
                file_entry("a/b/c.txt", 10),
                file_entry("a/d.txt", 5),
                dir_entry("empty"),
            ]
        )
        self.assertEqual(fs.file_count, 2)
        self.assertEqual(fs.dir_count, 3)
        self.assertEqual(fs.total_bytes, 15)
        a = fs.by_path["a"]
        b = fs.by_path["a/b"]
        self.assertTrue(a.is_dir)
        self.assertTrue(a.synthetic)
        self.assertTrue(b.synthetic)
        self.assertFalse(fs.by_path["empty"].synthetic)
        self.assertEqual([n.name for n in fs.root.children], ["a", "empty"])
        self.assertEqual([n.name for n in a.children], ["b", "d.txt"])
        self.assertEqual(fs.by_path["a/b/c.txt"].parent, b)

    def test_explicit_directory_upgrades_implicit(self):
        fs = build_vfs(
            [
                file_entry("a/b.txt", 1),
                dir_entry("a", ModTime="2020-05-06T07:08:09Z"),
            ]
        )
        a = fs.by_path["a"]
        self.assertFalse(a.synthetic)
        self.assertEqual(a.modtime.year, 2020)
        self.assertEqual(fs.issues.errors, 0)
        self.assertEqual(fs.issues.warnings, 0)

    def test_duplicate_path_keeps_first(self):
        fs = build_vfs([file_entry("x", 1), file_entry("x", 2)])
        self.assertEqual(fs.by_path["x"].size, 1)
        self.assertEqual(fs.file_count, 1)
        self.assertGreaterEqual(fs.issues.warnings, 1)

    def test_file_directory_conflict(self):
        fs = build_vfs([file_entry("x", 1), dir_entry("x")])
        self.assertFalse(fs.by_path["x"].is_dir)
        self.assertEqual(fs.dir_count, 0)
        self.assertGreaterEqual(fs.issues.warnings, 1)

    def test_unicode_and_spaces(self):
        path = "한글 폴더/파일 이름 (1).txt"
        fs = build_vfs([file_entry(path, 7)])
        node = fs.by_path[path]
        self.assertEqual(node.name, "파일 이름 (1).txt")
        self.assertEqual(node.parent.name, "한글 폴더")
        self.assertEqual(node.size, 7)

    def test_missing_path_uses_name(self):
        fs = build_vfs(
            [{"Name": "z.txt", "Size": 5, "IsDir": False, "MimeType": "text/plain"}]
        )
        self.assertIn("z.txt", fs.by_path)
        self.assertGreaterEqual(fs.issues.warnings, 1)

    def test_malformed_entries_are_reported_not_fatal(self):
        fs = build_vfs(
            [
                None,
                {"Size": 1},
                {"Path": 42, "Name": 42},
                file_entry("ok.txt", 1),
            ]
        )
        self.assertEqual(fs.file_count, 1)
        self.assertIn("ok.txt", fs.by_path)
        self.assertGreaterEqual(fs.issues.warnings, 3)

    def test_parent_directory_conflict_skips_entry(self):
        fs = build_vfs(
            [file_entry("a", 1), file_entry("a/b.txt", 2), dir_entry("ok")]
        )
        self.assertFalse(fs.by_path["a"].is_dir)
        self.assertNotIn("a/b.txt", fs.by_path)
        self.assertGreaterEqual(fs.issues.errors, 1)

    def test_sort_directories_first_case_insensitive(self):
        fs = build_vfs(
            [
                file_entry("b.txt"),
                file_entry("A.txt"),
                dir_entry("c"),
                dir_entry("B"),
            ]
        )
        self.assertEqual(
            [n.name for n in fs.root.children], ["B", "c", "A.txt", "b.txt"]
        )

    def test_sibling_indexes_match_children(self):
        fs = build_vfs(
            [
                dir_entry("dir1"),
                dir_entry("dir2"),
                file_entry("root.txt", 2),
            ]
        )
        for index, child in enumerate(fs.root.children):
            self.assertEqual(child.sibling_index, index)
        self.assertIs(fs.by_path["dir1"].parent, fs.root)
        self.assertEqual(fs.by_path["dir2"].sibling_index, 1)

    def test_deep_tree_does_not_recurse(self):
        depth = 1500
        path = "/".join(["d"] * depth + ["leaf.bin"])
        fs = build_vfs([file_entry(path, 1)])
        self.assertEqual(compute_dir_size(fs.root), 1)
        node = fs.root
        for _ in range(depth + 1):
            self.assertEqual(len(node.children), 1)
            node = node.children[0]
        self.assertEqual(node.name, "leaf.bin")

    def test_invalid_top_level(self):
        with self.assertRaises(ListingError):
            build_vfs({"Path": "a"})
        with self.assertRaises(ListingError):
            build_vfs("not a list")

    def test_duplicate_slash_and_dot_components(self):
        fs = build_vfs([file_entry("/a//./b/../c.txt", 3)])
        self.assertIn("a/c.txt", fs.by_path)
        self.assertEqual(fs.file_count, 1)


class LoadListingTests(unittest.TestCase):
    def _write(self, payload):
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
        handle.write(payload)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_empty_file(self):
        path = self._write(b"   \n")
        with self.assertRaises(ListingError):
            load_listing(path)

    def test_invalid_json(self):
        path = self._write(b'[{"Path": "x",}')
        with self.assertRaises(ListingError) as context:
            load_listing(path)
        self.assertIn("invalid JSON", str(context.exception))

    def test_missing_file(self):
        with self.assertRaises(ListingError):
            load_listing("/nonexistent/rrr-listing.json")

    def test_valid_round_trip(self):
        path = self._write(
            json.dumps([file_entry("a.txt", 4), dir_entry("dir")]).encode("utf-8")
        )
        fs = load_listing(path)
        self.assertEqual(fs.file_count, 1)
        self.assertEqual(fs.total_bytes, 4)
        self.assertEqual(fs.source, path)

    def test_empty_array_is_valid(self):
        path = self._write(b"[]")
        fs = load_listing(path)
        self.assertEqual(len(fs.root.children), 0)


class DirSizeTests(unittest.TestCase):
    def setUp(self):
        self.fs = build_vfs(
            [
                file_entry("a/f1.bin", 100),
                file_entry("a/sub/f2.bin", 20),
                file_entry("b/f3.bin", 7),
                file_entry("root.bin", 3),
                dir_entry("empty"),
            ]
        )

    def test_aggregate_sizes(self):
        self.assertEqual(compute_dir_size(self.fs.by_path["a"]), 120)
        self.assertEqual(compute_dir_size(self.fs.by_path["a/sub"]), 20)
        self.assertEqual(compute_dir_size(self.fs.by_path["empty"]), 0)
        self.assertEqual(compute_dir_size(self.fs.root), 130)
        self.assertEqual(self.fs.total_bytes, 130)

    def test_file_size(self):
        self.assertEqual(compute_dir_size(self.fs.by_path["root.bin"]), 3)

    def test_cached_result_is_reused(self):
        node = self.fs.by_path["a"]
        self.assertEqual(compute_dir_size(node), 120)
        self.fs.by_path["a/f1.bin"].size = 999
        self.assertEqual(compute_dir_size(node), 120)

    def test_no_double_counting(self):
        self.assertEqual(compute_dir_size(self.fs.by_path["a"]), 120)


if __name__ == "__main__":
    unittest.main()
