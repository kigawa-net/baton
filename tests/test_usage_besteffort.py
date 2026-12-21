"""単発の操作ログは、ストアのロックが取れなくても画面へ 503 を返さない。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_usage", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_usage", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class Busy:
    def __enter__(self):
        raise baton.RelayError("共有ストアのロックを取れませんでした（baton:usage）。", 503)

    def __exit__(self, *a):
        return False


class UsageBestEffortTest(unittest.TestCase):
    def test_lock_timeout_is_swallowed(self):
        with mock.patch.object(baton, "USAGE_LOCK", Busy()):
            self.assertEqual(baton.usage_record("ui:x"), 0)

    def test_bad_key_still_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.usage_record("bad key")

    def test_batch_still_raises(self):
        with mock.patch.object(baton, "USAGE_LOCK", Busy()):
            with self.assertRaises(baton.RelayError):
                baton.usage_record_batch([{"k": "ui:x", "t": 1}])


if __name__ == "__main__":
    unittest.main()
