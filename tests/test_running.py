import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


def session(sid, busy=0, idle=0):
    return {"id": sid, "time": {"busy": busy, "idle": idle}}


class RunningTest(unittest.TestCase):
    def test_in_active_set(self):
        self.assertTrue(baton.session_is_running(session("s1"), {"s1"}))

    def test_busy_after_idle(self):
        # /active に無くても busy > idle なら実行中（Velink 事例）。
        self.assertTrue(baton.session_is_running(session("s1", busy=200, idle=100), set()))

    def test_idle_after_busy(self):
        self.assertFalse(baton.session_is_running(session("s1", busy=100, idle=200), set()))

    def test_never_ran(self):
        self.assertFalse(baton.session_is_running(session("s1"), set()))
        self.assertFalse(baton.session_is_running({"id": "s1"}, set()))

    def test_bad_types(self):
        self.assertFalse(baton.session_is_running(
            {"id": "s1", "time": {"busy": "x", "idle": 0}}, set()))


if __name__ == "__main__":
    unittest.main()
