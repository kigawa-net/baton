import datetime
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ScheduleTest(unittest.TestCase):
    def test_cron_parse_ok(self):
        parsed = baton.cron_parse("0 8 * * *")
        self.assertEqual(len(parsed), 5)
        self.assertEqual(parsed[0], {0})
        self.assertEqual(parsed[1], {8})

    def test_cron_parse_variants(self):
        self.assertEqual(baton.cron_parse("*/15 * * * *")[0], set(range(0, 60, 15)))
        self.assertEqual(baton.cron_parse("0 7 * * 1-5")[4], {1, 2, 3, 4, 5})

    def test_cron_parse_bad(self):
        for bad in ["", "0 8 * *", "0 8 * * * *", "x * * * *", "61 * * * *", "*/0 * * * *"]:
            with self.assertRaises(baton.RelayError, msg=bad):
                baton.cron_parse(bad)

    def test_cron_matches(self):
        parsed = baton.cron_parse("0 8 * * *")
        monday = datetime.datetime(2026, 11, 30, 8, 0)  # Monday
        self.assertTrue(baton.cron_matches(parsed, monday))
        self.assertFalse(baton.cron_matches(parsed, monday.replace(minute=1)))
        weekday = baton.cron_parse("0 7 * * 1-5")
        self.assertTrue(baton.cron_matches(weekday, monday.replace(hour=7)))
        self.assertFalse(baton.cron_matches(weekday, monday.replace(hour=7, day=29)))  # Sunday

    def test_cron_next(self):
        start = datetime.datetime(2026, 11, 30, 7, 59)  # Monday
        nxt = baton.cron_next("0 8 * * *", start)
        self.assertEqual((nxt.hour, nxt.minute, nxt.day), (8, 0, 30))
        nxt2 = baton.cron_next("0 8 * * *", start.replace(hour=8, minute=0))
        self.assertEqual((nxt2.month, nxt2.day, nxt2.hour, nxt2.minute), (12, 1, 8, 0))  # 翌日

    def test_validate_schedule(self):
        good = baton.validate_schedule({"name": "朝会", "cron": "0 8 * * *", "text": "hello"})
        self.assertEqual(good["cron"], "0 8 * * *")
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "", "cron": "0 8 * * *", "text": "x"})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "a", "cron": "bad", "text": "x"})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "a", "cron": "0 8 * * *", "text": "  "})
        partial = baton.validate_schedule({"enabled": False}, partial=True)
        self.assertEqual(partial, {"enabled": False})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"sessionID": "ses_1", "newSession": True}, partial=True)


if __name__ == "__main__":
    unittest.main()
