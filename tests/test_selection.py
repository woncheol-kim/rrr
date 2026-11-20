import unittest

from rrr.vfs import build_vfs, compute_dir_size, selection_stats
from tests.helpers import dir_entry, file_entry


class SelectionStatsTests(unittest.TestCase):
    def setUp(self):
        self.fs = build_vfs(
            [
                file_entry("a/f1.bin", 100),
                file_entry("a/sub/f2.bin", 10),
                file_entry("b/f3.bin", 7),
                file_entry("root.bin", 3),
                dir_entry("empty"),
            ]
        )

    def test_counts_and_file_sizes(self):
        stats = selection_stats(self.fs, {"a/f1.bin", "root.bin"})
        self.assertEqual(stats.files, 2)
        self.assertEqual(stats.dirs, 0)
        self.assertEqual(stats.total_entries, 2)
        self.assertEqual(stats.size, 103)
        self.assertFalse(stats.pending)

    def test_directory_size_is_recursive(self):
        compute_dir_size(self.fs.root)
        stats = selection_stats(self.fs, {"a", "b"})
        self.assertEqual(stats.dirs, 2)
        self.assertEqual(stats.size, 117)

    def test_nested_file_not_double_counted(self):
        compute_dir_size(self.fs.root)
        stats = selection_stats(self.fs, {"a", "a/f1.bin"})
        self.assertEqual(stats.files, 1)
        self.assertEqual(stats.dirs, 1)
        self.assertEqual(stats.total_entries, 2)
        self.assertEqual(stats.size, 110)

    def test_nested_directories_not_double_counted(self):
        compute_dir_size(self.fs.root)
        stats = selection_stats(self.fs, {"a", "a/sub", "a/sub/f2.bin"})
        self.assertEqual(stats.dirs, 2)
        self.assertEqual(stats.files, 1)
        self.assertEqual(stats.total_entries, 3)
        self.assertEqual(stats.size, 110)

    def test_pending_directory_size(self):
        stats = selection_stats(self.fs, {"a"})
        self.assertTrue(stats.pending)
        compute_dir_size(self.fs.by_path["a"])
        stats = selection_stats(self.fs, {"a"})
        self.assertFalse(stats.pending)
        self.assertEqual(stats.size, 110)

    def test_suppressed_inner_directory_does_not_require_size(self):
        outer = self.fs.by_path["a"]
        # Simulate a cached aggregate while the descendant's cache is still
        # empty; the inner selection must not request its own size.
        outer.dir_size = 110
        self.assertIsNone(self.fs.by_path["a/sub"].dir_size)
        stats = selection_stats(self.fs, {"a", "a/sub"})
        self.assertFalse(stats.pending)
        self.assertEqual(stats.size, 110)

    def test_missing_paths_ignored(self):
        stats = selection_stats(self.fs, {"nope", "", "a/f1.bin"})
        self.assertEqual(stats.total_entries, 1)
        self.assertEqual(stats.size, 100)

    def test_empty_selection(self):
        stats = selection_stats(self.fs, set())
        self.assertEqual(stats.total_entries, 0)
        self.assertEqual(stats.size, 0)
        self.assertFalse(stats.pending)


if __name__ == "__main__":
    unittest.main()
