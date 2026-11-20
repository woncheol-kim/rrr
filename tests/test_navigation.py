import unittest

from rrr.app import Browser
from rrr.vfs import build_vfs
from tests.helpers import dir_entry, file_entry


def make_browser():
    fs = build_vfs(
        [
            dir_entry("alpha"),
            dir_entry("beta"),
            file_entry("alpha/a1.txt", 10),
            file_entry("alpha/a2.txt", 20),
            file_entry("beta/b1.txt", 30),
            file_entry("file.txt", 5),
        ]
    )
    return Browser(fs)


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.browser = make_browser()

    def test_root_listing_sorted(self):
        self.assertEqual(
            [n.name for n in self.browser.visible()], ["alpha", "beta", "file.txt"]
        )
        self.assertEqual(self.browser.cursor, 0)

    def test_enter_directory_starts_at_first_entry(self):
        browser = self.browser
        browser.cursor = 2
        browser.enter(browser.fs.by_path["alpha"])
        self.assertEqual(browser.cwd.path, "alpha")
        self.assertEqual(browser.cursor, 0)
        self.assertEqual([n.name for n in browser.visible()], ["a1.txt", "a2.txt"])

    def test_parent_restores_cursor_to_child(self):
        browser = self.browser
        browser.enter(browser.fs.by_path["beta"])
        self.assertEqual(browser.cursor, 0)
        browser.go_parent()
        self.assertEqual(browser.cwd is browser.fs.root, True)
        self.assertEqual(browser.visible()[browser.cursor].name, "beta")

    def test_parent_at_root_is_safe(self):
        browser = self.browser
        browser.go_parent()
        self.assertIs(browser.cwd, browser.fs.root)
        self.assertTrue(browser.message)

    def test_root_jump(self):
        browser = self.browser
        browser.enter(browser.fs.by_path["alpha"])
        self.assertTrue(browser.go_root())
        self.assertIs(browser.cwd, browser.fs.root)

    def test_enter_file_has_no_effect(self):
        browser = self.browser
        browser.cursor = 2  # file.txt
        result = browser.enter_selected()
        self.assertEqual(result, "file")
        self.assertIs(browser.cwd, browser.fs.root)

    def test_movement_does_not_wrap(self):
        browser = self.browser
        browser.move(-1)
        self.assertEqual(browser.cursor, 0)
        browser.move(99)
        self.assertEqual(browser.cursor, 2)

    def test_half_and_full_page(self):
        browser = self.browser
        browser.move_half_page(1, 4)
        self.assertEqual(browser.cursor, 2)
        browser.home()
        browser.move_page(1, 2)
        self.assertEqual(browser.cursor, 2)
        browser.end()
        self.assertEqual(browser.cursor, 2)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.browser = make_browser()

    def test_selection_advances_cursor(self):
        browser = self.browser
        browser.toggle_selection()
        self.assertIn("alpha", browser.selected)
        self.assertEqual(browser.cursor, 1)

    def test_selection_at_last_entry_keeps_cursor(self):
        browser = self.browser
        browser.cursor = 2
        browser.toggle_selection()
        self.assertIn("file.txt", browser.selected)
        self.assertEqual(browser.cursor, 2)

    def test_selection_toggles_off(self):
        browser = self.browser
        browser.toggle_selection()
        browser.cursor = 0
        browser.toggle_selection()
        self.assertNotIn("alpha", browser.selected)

    def test_selection_persists_across_directories(self):
        browser = self.browser
        browser.toggle_selection()
        browser.enter(browser.fs.by_path["alpha"])
        self.assertIn("alpha", browser.selected)
        self.assertEqual(browser.selected, {"alpha"})

    def test_clear_selection(self):
        browser = self.browser
        browser.toggle_selection()
        browser.toggle_selection()
        self.assertTrue(browser.clear_selection())
        self.assertEqual(browser.selected, set())
        self.assertFalse(browser.clear_selection())

    def test_pre_selection_paths_are_normalized(self):
        browser = self.browser
        self.assertEqual(browser.select_paths(["/alpha//a1.txt"]), 1)
        self.assertIn("alpha/a1.txt", browser.selected)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.browser = make_browser()

    def test_directory_filter_is_case_insensitive(self):
        browser = self.browser
        browser.enter(browser.fs.by_path["alpha"])
        browser.set_query("A1")
        self.assertTrue(browser.filter_active)
        self.assertEqual([n.name for n in browser.visible()], ["a1.txt"])
        self.assertEqual(browser.cursor, 0)

    def test_parent_navigation_clears_filter(self):
        browser = self.browser
        browser.enter(browser.fs.by_path["alpha"])
        browser.set_query("a1")
        browser.confirm_search()
        self.assertTrue(browser.filter_active)
        browser.go_parent()
        self.assertFalse(browser.filter_active)
        self.assertIs(browser.cwd, browser.fs.root)

    def test_cancel_clears_filter_but_remembers_query(self):
        browser = self.browser
        browser.begin_search()
        browser.set_query("beta")
        browser.cancel_search()
        self.assertFalse(browser.filter_active)
        self.assertEqual(browser.last_query, "beta")
        self.assertEqual(len(browser.visible()), 3)

    def test_next_match_uses_last_query(self):
        browser = self.browser
        browser.begin_search()
        browser.set_query("beta")
        browser.cancel_search()
        self.assertEqual(browser.cursor, 0)
        self.assertTrue(browser.next_match(1))
        self.assertEqual(browser.visible()[browser.cursor].name, "beta")

    def test_next_match_wraps(self):
        browser = self.browser
        browser.cursor = 2
        browser.last_query = "alpha"
        self.assertTrue(browser.next_match(1))
        self.assertEqual(browser.visible()[browser.cursor].name, "alpha")

    def test_no_match_message(self):
        browser = self.browser
        browser.begin_search()
        browser.set_query("zzz")
        self.assertEqual(browser.visible(), [])
        self.assertFalse(browser.next_match(1))
        self.assertTrue(browser.message)

    def test_global_search_reveals_nested_match(self):
        browser = self.browser
        browser.begin_search()
        browser.set_scope("global")
        browser.set_query("b1.txt")
        self.assertTrue(browser.global_view())
        self.assertEqual(len(browser.visible()), 1)
        result = browser.enter_selected()
        self.assertEqual(result, "reveal")
        self.assertEqual(browser.cwd.path, "beta")
        self.assertEqual(browser.visible()[browser.cursor].name, "b1.txt")
        self.assertFalse(browser.filter_active)

    def test_global_search_matches_path_components(self):
        browser = self.browser
        browser.begin_search()
        browser.set_scope("global")
        browser.set_query("alpha/a2")
        names = [n.path for n in browser.visible()]
        self.assertEqual(names, ["alpha/a2.txt"])

    def test_global_parent_key_returns_to_browse_view(self):
        browser = self.browser
        browser.begin_search()
        browser.set_scope("global")
        browser.set_query("b1")
        browser.go_parent()
        self.assertFalse(browser.global_view())
        self.assertIs(browser.cwd, browser.fs.root)


if __name__ == "__main__":
    unittest.main()
