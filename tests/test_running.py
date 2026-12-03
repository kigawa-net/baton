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
        # ただし busy が古い（書き損ね）場合は終了扱い。
        now_ms = int(time.time() * 1000)
        self.assertTrue(baton.session_is_running(
            session("s1", busy=now_ms - 60_000, idle=now_ms - 120_000), set(), now_ms))
        self.assertFalse(baton.session_is_running(
            session("s1", busy=now_ms - 3600_000, idle=now_ms - 3700_000), set(), now_ms))
        self.assertTrue(baton.session_is_running({"id": "s1"}, {"s1"}, now_ms))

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


def wait_proc_cwd(pid, directory, timeout=5):
    """子プロセスが指定cwdで起動完了するまで待つ（fork直後の読み取り競合対策）。"""
    import os
    import time
    end = time.time() + timeout
    while time.time() < end:
        try:
            if os.readlink("/proc/%d/cwd" % pid) == directory:
                return True
        except OSError:
            pass
        time.sleep(0.05)
    return False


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

    def test_finished_session_ignores_stale_signals(self):
        # 完了記録あり（idle >= busy）なら、取り残しツールがあっても
        # 一覧検査をせず終了扱い。/message 取得もしない。
        now_ms = int(time.time() * 1000)
        sessions = [{"id": "ses_1", "time": {"busy": now_ms - 600_000, "idle": now_ms - 300_000,
                                             "updated": now_ms - 60_000}}]
        out, paths = self.run_list(sessions, [
            {"type": "assistant", "id": "m1", "content": [tool_part()]}])
        self.assertFalse(out[0]["active"])
        self.assertFalse(any("/message?" in p for p in paths))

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
                self.assertTrue(wait_proc_cwd(proc.pid, tmp))
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 10 * 60_000}}]
                out, paths = self.run_list(sessions, [])
                self.assertTrue(out[0]["active"])
                self.assertFalse(any("/message?" in p for p in paths))
            finally:
                proc.kill()
                proc.wait()

    def test_old_session_orphan_does_not_mark_running(self):
        import subprocess
        now_ms = int(time.time() * 1000)
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(wait_proc_cwd(proc.pid, tmp))
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 3600_000}}]
                out, _ = self.run_list(sessions, [])
                self.assertFalse(out[0]["active"])
            finally:
                proc.kill()
                proc.wait()

    def test_opencode_descendant_requires_recent(self):
        import os
        import subprocess
        now_ms = int(time.time() * 1000)
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            orig = baton.opencode_server_pid
            baton.opencode_server_pid = lambda: os.getpid()
            try:
                self.assertTrue(wait_proc_cwd(proc.pid, tmp))
                # 置きっぱなし（更新が古い）は実行中扱いにしない。
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 3600_000}}]
                out, _ = self.run_list(sessions, [])
                self.assertFalse(out[0]["active"])
                # 直近更新なら従来通り実行中。
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 60_000}}]
                out, _ = self.run_list(sessions, [])
                self.assertTrue(out[0]["active"])
            finally:
                baton.opencode_server_pid = orig
                proc.kill()
                proc.wait()


class BgProcessTest(unittest.TestCase):
    def test_dir_match_exact_only(self):
        procs = {10: (1, 0, "/a/b", ""), 11: (1, 0, "/a/b/c", ""), 12: (1, 0, "/x", "")}
        self.assertTrue(baton.session_has_bg_process("/a/b", procs, None, True))
        self.assertTrue(baton.session_has_bg_process("/a/b/", procs, None, True))
        # サブディレクトリのプロセスは上位セッションに付けない（過検出の原因）。
        self.assertFalse(baton.session_has_bg_process("/a", procs, None, True))
        self.assertFalse(baton.session_has_bg_process("/a/bc", procs, None, True))
        self.assertFalse(baton.session_has_bg_process(None, procs, None, True))
        self.assertFalse(baton.session_has_bg_process("", procs, None, True))
        self.assertFalse(baton.session_has_bg_process("/a/b", {}, None, True))

    def test_recent_gate(self):
        procs = {10: (1, 0, "/a/b", "")}
        self.assertTrue(baton.session_has_bg_process("/a/b", procs, None, True))
        self.assertFalse(baton.session_has_bg_process("/a/b", procs, None, False))

    def test_tty_gated_for_orphans(self):
        procs = {10: (1, 5, "/a/b", "")}
        self.assertFalse(baton.session_has_bg_process("/a/b", procs, None, True))

    def test_descendant_requires_recent(self):
        procs = {100: (1, 0, "/", "init"), 10: (100, 5, "/a/b", "train")}
        self.assertTrue(baton.session_has_bg_process("/a/b", procs, 100, True))
        self.assertFalse(baton.session_has_bg_process("/a/b", procs, 100, False))

    def test_stale_busy_is_not_running(self):
        now_ms = int(time.time() * 1000)
        old = now_ms - (baton.STALE_BUSY_SECONDS + 60) * 1000
        self.assertFalse(baton.session_is_running(
            {"id": "s1", "time": {"busy": old, "idle": old - 1000}}, set(), now_ms))

    def test_has_finished(self):
        now_ms = int(time.time() * 1000)
        self.assertTrue(baton.session_has_finished(
            {"id": "s", "time": {"busy": now_ms - 600_000, "idle": now_ms - 300_000}}))
        self.assertFalse(baton.session_has_finished(
            {"id": "s", "time": {"busy": now_ms - 300_000, "idle": now_ms - 600_000}}))
        self.assertFalse(baton.session_has_finished({"id": "s", "time": {}}))
        self.assertFalse(baton.session_has_finished(
            {"id": "s", "time": {"busy": "x", "idle": 1}}))

    def test_oc_infra_excluded(self):
        procs = {100: (1, 0, "/", "opencode serve"),
                 101: (100, 0, "/a/b", "opencode-pty helper"),
                 10: (101, 0, "/a/b", "sleep 30")}
        # 自前の基盤（server本体・pty）は対象外。子孫のsleepは対象（直近更新に限る）。
        self.assertTrue(baton.session_has_bg_process("/a/b", procs, 100, True))
        self.assertFalse(baton.session_has_bg_process("/a/b", procs, 100, False))
        procs_only_infra = {100: (1, 0, "/", "opencode serve"),
                            101: (100, 0, "/a/b", "opencode-pty helper")}
        self.assertFalse(baton.session_has_bg_process("/a/b", procs_only_infra, 100, True))

    def test_is_oc_infra(self):
        self.assertTrue(baton.is_oc_infra("/home/x/.opencode/bin/opencode serve --service"))
        self.assertTrue(baton.is_oc_infra("/home/x/.cache/opencode/bin/opencode-pty/0.5/opencode-pty"))
        self.assertFalse(baton.is_oc_infra("target/release/nexyra-cli serve"))
        self.assertFalse(baton.is_oc_infra(""))
        self.assertFalse(baton.is_oc_infra(None))

    def test_is_descendant(self):
        procs = {100: (1, 0, "/", ""), 10: (100, 0, "/a", ""), 11: (10, 0, "/a", "")}
        self.assertTrue(baton.is_descendant(11, 100, procs))
        self.assertTrue(baton.is_descendant(10, 100, procs))
        self.assertFalse(baton.is_descendant(11, 999, procs))
        self.assertFalse(baton.is_descendant(777, 100, procs))
        self.assertFalse(baton.is_descendant(100, 100, procs))

    def test_proc_stat_info_self(self):
        import os
        info = baton.proc_stat_info(os.getpid())
        self.assertIsNotNone(info)
        ppid, tty = info
        self.assertIsInstance(ppid, int)
        self.assertIsInstance(tty, int)

    def test_opencode_server_pid_shape(self):
        pid = baton.opencode_server_pid()
        self.assertTrue(pid is None or isinstance(pid, int))

    def test_scan_processes(self):
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                procs = baton.scan_processes(exclude_pids={os.getpid()})
                self.assertIn(proc.pid, procs)
                _, _, cwd, _ = procs[proc.pid]
                self.assertEqual(cwd, tmp)
            finally:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    unittest.main()
