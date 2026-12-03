import importlib.machinery
import importlib.util
import tempfile
import time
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


class ListLiveTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def run_list(self, sessions, messages):
        paths = []

        def fake_oc(method, path, body=None, timeout=120):
            paths.append(path)
            if path.startswith("/api/session?"):
                return {"data": sessions}
            if path == "/api/session/active":
                return {"data": {}}
            if "/message?" in path:
                return {"data": messages}
            raise AssertionError(f"unexpected: {method} {path}")

        orig = baton.oc_request
        baton.oc_request = fake_oc
        try:
            result = self.handler().list_sessions({})
        finally:
            baton.oc_request = orig
        return result["sessions"], paths

    def test_recent_idle_with_live_tool(self):
        now_ms = int(time.time() * 1000)
        sessions = [{"id": "ses_1", "time": {"busy": 0, "idle": 0, "updated": now_ms - 60_000}}]
        out, _ = self.run_list(sessions, [
            {"type": "assistant", "id": "m1", "content": [tool_part()]}])
        self.assertTrue(out[0]["active"])

    def test_old_updated_skips_fetch(self):
        now_ms = int(time.time() * 1000)
        sessions = [{"id": "ses_1", "time": {"busy": 0, "idle": 0,
                                             "updated": now_ms - 10 * 60_1000}}]
        out, paths = self.run_list(sessions, [
            {"type": "assistant", "id": "m1", "content": [tool_part()]}])
        self.assertFalse(out[0]["active"])
        self.assertFalse(any("/message?" in p for p in paths))

    def test_pending_question_does_not_sink(self):
        now_ms = int(time.time() * 1000)
        sessions = [{"id": "ses_1", "time": {"busy": 0, "idle": 0, "updated": now_ms - 60_000}}]
        q = dict(tool_part(), name="question")
        out, _ = self.run_list(sessions, [
            {"type": "assistant", "id": "m1", "content": [q]}])
        self.assertFalse(out[0]["active"])

    def test_background_process_marks_running(self):
        import os
        import subprocess
        now_ms = int(time.time() * 1000)
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 3600_000}}]
                out, paths = self.run_list(sessions, [])
                self.assertTrue(out[0]["active"])
                self.assertFalse(any("/message?" in p for p in paths))
            finally:
                proc.kill()
                proc.wait()


class LiveProcessTest(unittest.TestCase):
    def test_dir_match(self):
        cwds = {"/a/b", "/a/b/c", "/x"}
        self.assertTrue(baton.dir_has_live_process("/a/b", cwds))
        self.assertTrue(baton.dir_has_live_process("/a/b/", cwds))
        self.assertFalse(baton.dir_has_live_process("/a/bc", cwds))
        self.assertFalse(baton.dir_has_live_process("/a", {"/a-b"}))
        self.assertFalse(baton.dir_has_live_process(None, cwds))
        self.assertFalse(baton.dir_has_live_process("", cwds))
        self.assertFalse(baton.dir_has_live_process("/a/b", set()))

    def test_proc_tty_nr_self(self):
        import os
        self.assertIsInstance(baton.proc_tty_nr(os.getpid()), int)

    def test_detached_sleep_detected(self):
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                dirs = baton.live_process_dirs(exclude_pids={os.getpid()})
                self.assertIn(tmp, dirs)
            finally:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    unittest.main()
