import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


def session(sid, busy=0, idle=0):
    return {"id": sid, "time": {"busy": busy, "idle": idle}}


def tool_part(status="running", executed=False, name="shell"):
    return {"type": "tool", "id": "call_1", "name": name, "executed": executed,
            "state": {"status": status}}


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


class LiveToolTest(unittest.TestCase):
    def test_running_tool(self):
        self.assertTrue(baton.tool_is_live(tool_part()))
        self.assertTrue(baton.message_has_live_tool(
            {"type": "assistant", "content": [tool_part()]}))

    def test_completed_tool(self):
        self.assertFalse(baton.tool_is_live(tool_part(status="completed", executed=True)))
        self.assertFalse(baton.message_has_live_tool(
            {"type": "assistant", "content": [tool_part(status="completed", executed=True)]}))

    def test_non_tool(self):
        self.assertFalse(baton.tool_is_live({"type": "text"}))
        self.assertFalse(baton.tool_is_live(None))
        self.assertFalse(baton.message_has_live_tool({"type": "assistant", "content": []}))
        self.assertFalse(baton.message_has_live_tool(None))

    def test_list_messages_running_flag(self):
        handler = object.__new__(baton.Handler)
        with tempfile.TemporaryDirectory() as tmp:
            handler.server = SimpleNamespace(directory=tmp)
            orig = baton.oc_request
            try:
                baton.oc_request = lambda method, path, body=None, timeout=120: {
                    "data": [{"type": "assistant", "id": "m1",
                              "content": [tool_part()]}]}
                view = handler.list_messages({"sessionID": ["ses_1"]})
                self.assertTrue(view["running"])
                baton.oc_request = lambda method, path, body=None, timeout=120: {
                    "data": [{"type": "assistant", "id": "m1",
                              "content": [tool_part(status="completed", executed=True)]}]}
                view = handler.list_messages({"sessionID": ["ses_1"]})
                self.assertFalse(view["running"])
            finally:
                baton.oc_request = orig


if __name__ == "__main__":
    unittest.main()
