import datetime as dt
import unittest

from rrr.format import exact_size, format_time, human_size, parse_time


class HumanSizeTests(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(human_size(0), "0B")
        self.assertEqual(human_size(1023), "1023B")

    def test_units(self):
        self.assertEqual(human_size(1024), "1.0K")
        self.assertEqual(human_size(1536), "1.5K")
        self.assertEqual(human_size(10 * 1024), "10K")
        self.assertEqual(human_size(1024 ** 2), "1.0M")
        self.assertEqual(human_size(1024 ** 3), "1.0G")
        self.assertEqual(human_size(1024 ** 4), "1.0T")
        self.assertEqual(human_size(1024 ** 5), "1.0P")

    def test_placeholders(self):
        self.assertEqual(human_size(None), "-")
        self.assertEqual(human_size(None, placeholder="?"), "?")
        self.assertEqual(human_size(-4), "-")
        self.assertEqual(human_size(True), "-")

    def test_exact_size(self):
        self.assertEqual(exact_size(1234567), "1,234,567")
        self.assertEqual(exact_size(None), "?")


class ParseTimeTests(unittest.TestCase):
    def test_nanoseconds_and_zulu(self):
        value = parse_time("2024-05-01T12:30:00.123456789Z")
        self.assertIsNotNone(value)
        self.assertEqual(value.year, 2024)
        self.assertEqual(value.microsecond, 123456)
        self.assertIsNotNone(value.tzinfo)

    def test_offset(self):
        value = parse_time("2024-05-01T12:30:00+09:00")
        self.assertIsNotNone(value)
        self.assertEqual(value.utcoffset(), dt.timedelta(hours=9))

    def test_space_separator(self):
        value = parse_time("2024-05-01 12:30:00")
        self.assertIsNotNone(value)
        self.assertEqual(value.minute, 30)

    def test_invalid(self):
        self.assertIsNone(parse_time("not a date"))
        self.assertIsNone(parse_time(""))
        self.assertIsNone(parse_time(None))
        self.assertIsNone(parse_time(True))
        self.assertIsNone(parse_time(12345.5))

    def test_format_time(self):
        value = dt.datetime(2024, 5, 1, 12, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(format_time(value), "2024-05-01 12:30")
        self.assertEqual(format_time(value, compact=True), "05-01 12:30")
        self.assertEqual(format_time(None), "-")


if __name__ == "__main__":
    unittest.main()
