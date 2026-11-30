import datetime
import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class UpdateTest(unittest.TestCase):
    def test_files_differ(self):
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory) / "a"
            b = Path(directory) / "b"
            a.write_text("x", encoding="utf-8")
            b.write_text("x", encoding="utf-8")
            self.assertFalse(baton.files_differ(a, b))
            b.write_text("y", encoding="utf-8")
            self.assertTrue(baton.files_differ(a, b))
            self.assertTrue(baton.files_differ(a, Path(directory) / "missing"))

    def test_should_check_update(self):
        now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
        self.assertFalse(baton.should_check_update(now, 0, now))
        self.assertFalse(baton.should_check_update(now, -5, now))
        self.assertTrue(baton.should_check_update(None, 60, now))
        before = now - datetime.timedelta(minutes=59)
        self.assertFalse(baton.should_check_update(before, 60, now))
        before = now - datetime.timedelta(minutes=60)
        self.assertTrue(baton.should_check_update(before, 60, now))

    def test_read_version(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "baton"
            path.write_text('VERSION = "0.7.0"\n', encoding="utf-8")
            self.assertEqual(baton.read_version(path), "0.7.0")
            self.assertIsNone(baton.read_version(Path(directory) / "missing"))

    def test_run_update_check_no_repo(self):
        original = dict(baton.UPDATE_STATE)
        try:
            baton.UPDATE_STATE["repo"] = "/tmp/definitely-not-a-baton-repo-xyz"
            result = baton.run_update_check(reason="test")
            self.assertFalse(result["updated"])
            self.assertIn("skip", result["result"])
            self.assertIsNotNone(baton.UPDATE_STATE["lastCheck"])
        finally:
            baton.UPDATE_STATE.update(original)


if __name__ == "__main__":
    unittest.main()
