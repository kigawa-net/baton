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
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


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


class StallTest(unittest.TestCase):
    """固まった run（実行中のまま長時間無進捗）の検出。

    OpenCode は固まった run を /active から降ろさないことがあり、baton は
    /active を正とするため実行中表示が数時間続く。進捗（メッセージ更新）が
    古い実行は「応答なし」として区別する。
    """

    def test_stall_seconds_none_when_no_times(self):
        self.assertIsNone(baton.session_stall_seconds({"id": "s1"}))
        self.assertIsNone(baton.session_stall_seconds({"id": "s1", "time": {}}))
        self.assertIsNone(baton.session_stall_seconds(
            {"id": "s1", "time": {"busy": "x", "updated": None}}))

    def test_stall_seconds_uses_latest_progress(self):
        now_ms = 10_000_000
        self.assertEqual(baton.session_stall_seconds(
            {"id": "s1", "time": {"busy": now_ms - 1000, "updated": now_ms - 500}},
            now_ms), 500)
        self.assertEqual(baton.session_stall_seconds(
            {"id": "s1", "time": {"busy": now_ms - 100}}, now_ms), 100)
        self.assertEqual(baton.session_stall_seconds(
            {"id": "s1", "time": {"busy": now_ms - 900, "updated": now_ms - 100}},
            now_ms), 100)

    def test_stalled_requires_running(self):
        now_ms = int(time.time() * 1000)
        old = {"id": "s1", "time": {"busy": now_ms - 10 * 3600_000}}
        self.assertTrue(baton.session_is_stalled(old, True, now_ms))
        self.assertFalse(baton.session_is_stalled(old, False, now_ms))

    def test_stalled_threshold(self):
        now_ms = int(time.time() * 1000)
        fresh = {"id": "s1", "time": {"busy": now_ms - 60_000}}
        self.assertFalse(baton.session_is_stalled(fresh, True, now_ms))
        stale = {"id": "s1",
                 "time": {"busy": now_ms - (baton.RUN_STALL_SECONDS + 60) * 1000}}
        self.assertTrue(baton.session_is_stalled(stale, True, now_ms))

    def test_simplify_marks_stalled(self):
        handler = object.__new__(baton.Handler)
        now_ms = int(time.time() * 1000)
        stuck = {"id": "s1", "time": {"busy": now_ms - 2 * 3600_000, "idle": 0,
                                      "updated": now_ms - 2 * 3600_000}}
        out = handler.simplify_session(stuck, {"s1"})
        self.assertTrue(out["active"])
        self.assertTrue(out["stalled"])
        fresh = {"id": "s2", "time": {"busy": now_ms - 60_000, "idle": 0}}
        out = handler.simplify_session(fresh, {"s2"})
        self.assertTrue(out["active"])
        self.assertFalse(out["stalled"])
        # 実行中でなければ固まっていても付けない。
        out = handler.simplify_session(stuck, set())
        self.assertFalse(out["active"])
        self.assertFalse(out["stalled"])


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
            baton._SESSION_INDEX["by_id"].clear()  # 一覧由来の索引が判定に効くため

            def fake(active, messages):
                def call(method, path, body=None, timeout=120):
                    if path == "/api/session/active":
                        return {"data": {sid: {} for sid in active}}
                    return {"data": messages}
                return call

            stale = [{"type": "assistant", "id": "m1", "content": [tool_part()]}]
            try:
                # /active に居れば実行中。
                baton.oc_request = fake({"ses_1"}, stale)
                self.assertTrue(handler.list_messages({"sessionID": ["ses_1"]})["running"])
                # 索引が無ければ /active のみを見従える（従来どおり）。
                baton.oc_request = fake(set(), stale)
                self.assertFalse(handler.list_messages({"sessionID": ["ses_1"]})["running"])
                # /active に居なくても、一覧と同じ根拠（最近の更新＋未完了ツール）なら
                # 実行中。一覧の ▶ と本文の実行中が食い違うのを防ぐ。
                now_ms = int(time.time() * 1000)
                baton.index_sessions([{"id": "ses_1", "time": {
                    "busy": now_ms - 60_000, "idle": 0,
                    "updated": now_ms - 60_000}}])
                self.assertTrue(handler.list_messages({"sessionID": ["ses_1"]})["running"])
                # 完了済み（idle >= busy）なら取り残しツールがあっても実行中にしない。
                baton._SESSION_INDEX["by_id"].clear()
                baton.index_sessions([{"id": "ses_1", "time": {
                    "busy": now_ms - 600_000, "idle": now_ms - 300_000,
                    "updated": now_ms - 60_000}}])
                self.assertFalse(handler.list_messages({"sessionID": ["ses_1"]})["running"])
                # 更新が古い（LIVE_CHECK_SECONDS 超）なら実行中にしない。
                baton._SESSION_INDEX["by_id"].clear()
                baton.index_sessions([{"id": "ses_1", "time": {
                    "busy": 0, "idle": 0,
                    "updated": now_ms - 10 * 60_000}}])
                self.assertFalse(handler.list_messages({"sessionID": ["ses_1"]})["running"])
                # /active に居れば、ツールの状態に関係なく実行中。
                done = [{"type": "assistant", "id": "m1",
                         "content": [tool_part(status="completed", executed=True)]}]
                baton.oc_request = fake({"ses_1"}, done)
                self.assertTrue(handler.list_messages({"sessionID": ["ses_1"]})["running"])
            finally:
                baton.oc_request = orig
                baton._SESSION_INDEX["by_id"].clear()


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
    def setUp(self):
        # 一覧のキャッシュ（20秒）がテスト間で共有されないようにする。
        baton.invalidate_sessions_cache()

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
        env = dict(os.environ, OPENCODE_SESSION_ID="ses_9")
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            orig = baton.opencode_server_pid
            baton.opencode_server_pid = lambda: os.getpid()
            try:
                self.assertTrue(wait_proc_cwd(proc.pid, tmp))
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 60_000}}]
                out, _ = self.run_list(sessions, [])
                self.assertTrue(out[0]["active"])
            finally:
                baton.opencode_server_pid = orig
                proc.kill()
                proc.wait()

    def test_other_session_process_does_not_mark_running(self):
        # 同じディレクトリで別セッションが起動したプロセスは実行中にしない。
        import os
        import subprocess
        now_ms = int(time.time() * 1000)
        env = dict(os.environ, OPENCODE_SESSION_ID="ses_other")
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            orig = baton.opencode_server_pid
            baton.opencode_server_pid = lambda: os.getpid()
            try:
                self.assertTrue(wait_proc_cwd(proc.pid, tmp))
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 60_000}}]
                out, _ = self.run_list(sessions, [])
                self.assertFalse(out[0]["active"])
            finally:
                baton.opencode_server_pid = orig
                proc.kill()
                proc.wait()

    def test_old_session_orphan_does_not_mark_running(self):
        import os
        import subprocess
        now_ms = int(time.time() * 1000)
        env = dict(os.environ, OPENCODE_SESSION_ID="ses_9")
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True, env=env,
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
            finally:
                baton.opencode_server_pid = orig
                proc.kill()
                proc.wait()

    def test_process_without_session_env_does_not_mark_running(self):
        # OpenCode 由来と分からないプロセスは数えない。
        import os
        import subprocess
        now_ms = int(time.time() * 1000)
        env = {k: v for k, v in os.environ.items() if k != "OPENCODE_SESSION_ID"}
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                ["sleep", "30"], cwd=tmp, start_new_session=True, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            orig = baton.opencode_server_pid
            baton.opencode_server_pid = lambda: os.getpid()
            try:
                self.assertTrue(wait_proc_cwd(proc.pid, tmp))
                sessions = [{"id": "ses_9", "location": {"directory": tmp},
                             "time": {"busy": 0, "idle": 0,
                                      "updated": now_ms - 60_000}}]
                out, _ = self.run_list(sessions, [])
                self.assertFalse(out[0]["active"])
            finally:
                baton.opencode_server_pid = orig
                proc.kill()
                proc.wait()


class LiveOwnersTest(unittest.TestCase):
    def owners(self, procs, oc_pid, dirs, mapping):
        return baton.session_live_owners(
            procs, oc_pid, dirs, owner_of=lambda pid: mapping.get(pid))

    def test_attributes_by_env_not_directory(self):
        procs = {100: (1, 0, "/", "init"),
                 10: (100, 0, "/a/b", "train"),
                 11: (100, 0, "/a/b", "docker push"),
                 12: (100, 0, "/a/b/c", "sleep 30"),
                 13: (100, 0, "/x", "sleep 30")}
        mapping = {10: "ses_1", 11: "ses_2", 12: "ses_1", 13: "ses_3"}
        # 同じディレクトリでも、所有セッションだけを返す。
        self.assertEqual(self.owners(procs, 100, ["/a/b"], mapping),
                         {"ses_1", "ses_2"})
        # 末尾スラッシュは同じ扱い。
        self.assertEqual(self.owners(procs, 100, ["/a/b/"], mapping),
                         {"ses_1", "ses_2"})
        # サブディレクトリのプロセスは上位ディレクトリに付けない。
        self.assertEqual(self.owners(procs, 100, ["/a"], mapping), set())

    def test_unknown_owner_not_counted(self):
        procs = {100: (1, 0, "/", "init"), 10: (100, 0, "/a", "x")}
        self.assertEqual(self.owners(procs, 100, ["/a"], {}), set())

    def test_descendant_required(self):
        procs = {100: (1, 0, "/", "init"),
                 200: (1, 0, "/a", "x"),
                 10: (200, 0, "/a", "x")}
        mapping = {10: "ses_1", 200: "ses_2"}
        self.assertEqual(self.owners(procs, 100, ["/a"], mapping), set())

    def test_empty_inputs(self):
        self.assertEqual(self.owners({}, 100, ["/a"], {}), set())
        self.assertEqual(self.owners({10: (1, 0, "/a", "x")}, 100, [], {}), set())
        self.assertEqual(self.owners({10: (1, 0, "/a", "x")}, 100, [None, ""], {}), set())

    def test_infra_excluded(self):
        procs = {100: (1, 0, "/", "init"),
                 10: (100, 0, "/a", "opencode-pty helper"),
                 11: (100, 0, "/a", "opencode serve --service"),
                 12: (100, 0, "/a", "train")}
        mapping = {10: "ses_1", 11: "ses_1", 12: "ses_2"}
        self.assertEqual(self.owners(procs, 100, ["/a"], mapping), {"ses_2"})

    def test_stale_busy_is_not_running(self):
        now_ms = int(time.time() * 1000)
        old = now_ms - (baton.STALE_BUSY_SECONDS + 60) * 1000
        self.assertFalse(baton.session_is_running(
            {"id": "s1", "time": {"busy": old, "idle": old - 1000}}, set(), now_ms))

    def test_old_busy_after_idle_is_not_running(self):
        # 失敗した run の書き残し（10分前の busy > idle）は実行中にしない。
        now_ms = int(time.time() * 1000)
        self.assertFalse(baton.session_is_running(
            {"id": "s1", "time": {"busy": now_ms - 600_000,
                                  "idle": now_ms - 900_000}}, set(), now_ms))

    def test_has_finished(self):
        now_ms = int(time.time() * 1000)
        self.assertTrue(baton.session_has_finished(
            {"id": "s", "time": {"busy": now_ms - 600_000, "idle": now_ms - 300_000}}))
        self.assertFalse(baton.session_has_finished(
            {"id": "s", "time": {"busy": now_ms - 300_000, "idle": now_ms - 600_000}}))
        self.assertFalse(baton.session_has_finished({"id": "s", "time": {}}))
        self.assertFalse(baton.session_has_finished(
            {"id": "s", "time": {"busy": "x", "idle": 1}}))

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
