"""起動中（pod の起動待ち・送信待ちの預かり）も実行中の判定にする。

起動中は一覧の ▶・並び順・実行中のみの絞り込み・ヘッダーの「実行中」を
実行中として扱う。本文のバーは起動中の案内（「OpenCode を起動中…」）を
出したままにし、停止中で保存会話を読んでいるだけのときは実行中にしない。
"""
import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
loader = importlib.machinery.SourceFileLoader("baton_startuprunning", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False


class StartupRunningBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfgdir = Path(tmp.name)
        self.dir = tmp.name
        patch = mock.patch.object(baton, "CONFIG_DIR", self.cfgdir)
        patch.start()
        self.addCleanup(patch.stop)
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=self.dir)

    def write_queue(self, session_ids):
        (self.cfgdir / "send-queue.json").write_text(json.dumps({
            "queue": [{"id": "q%d" % i, "sessionID": sid}
                      for i, sid in enumerate(session_ids)],
            "failures": [],
        }), encoding="utf-8")


class MessagesViewStartupTest(StartupRunningBase):
    def setUp(self):
        super().setUp()
        active = mock.patch.object(baton, "active_session_ids", return_value=set())
        active.start()
        self.addCleanup(active.stop)
        inbox = mock.patch.object(baton, "session_inbox_cached",
                                  return_value={"inbox": []})
        inbox.start()
        self.addCleanup(inbox.stop)

    def view(self, offline, waking, queued=()):
        self.write_queue(queued)
        fetch = mock.patch.object(
            baton, "_fetch_conversation",
            return_value=([], offline, waking, 123.0 if offline else None))
        fetch.start()
        self.addCleanup(fetch.stop)
        return self.handler.list_messages(
            {"sessionID": ["ses_x"], "limit": ["20"], "tail": ["1"]})

    def test_waking_is_running(self):
        out = self.view(offline=True, waking=True)
        self.assertTrue(out["offline"])
        self.assertTrue(out["waking"])
        self.assertTrue(out["running"])

    def test_queued_while_starting_is_running(self):
        out = self.view(offline=True, waking=False, queued=["ses_x"])
        self.assertTrue(out["offline"])
        self.assertEqual(out["queued"], 1)
        self.assertTrue(out["running"])

    def test_asleep_without_queue_is_not_running(self):
        out = self.view(offline=True, waking=False)
        self.assertFalse(out["running"])

    def test_online_with_queued_prompt_is_running(self):
        with mock.patch.object(baton, "session_running_from_messages",
                               return_value=False):
            out = self.view(offline=False, waking=False, queued=["ses_x"])
        self.assertTrue(out["running"])
        self.assertNotIn("queued", out)


class SessionStartupWaitTest(StartupRunningBase):
    def test_waking_offline_session(self):
        with mock.patch.object(baton, "coldstart_waking",
                               lambda name: name == "b"), \
                mock.patch.object(baton, "coldstart_wake_window",
                                  lambda name: False):
            self.assertTrue(baton.session_startup_wait(
                {"id": "ses_x", "offline": True, "backend": "b"}))
            self.assertFalse(baton.session_startup_wait(
                {"id": "ses_y", "offline": True, "backend": "c"}))

    def test_wake_window_counts_as_startup(self):
        with mock.patch.object(baton, "coldstart_waking", lambda name: False), \
                mock.patch.object(baton, "coldstart_wake_window",
                                  lambda name: name == "b"):
            self.assertTrue(baton.session_startup_wait(
                {"id": "ses_x", "offline": True, "backend": "b"}))

    def test_queued_counts_even_when_online(self):
        self.write_queue(["ses_x"])
        with mock.patch.object(baton, "coldstart_waking", lambda name: False), \
                mock.patch.object(baton, "coldstart_wake_window",
                                  lambda name: False):
            self.assertTrue(baton.session_startup_wait(
                {"id": "ses_x", "offline": False, "backend": "b"}))
            self.assertFalse(baton.session_startup_wait(
                {"id": "ses_y", "offline": False, "backend": "b"}))

    def test_asleep_without_queue_is_not_startup(self):
        self.write_queue([])
        with mock.patch.object(baton, "coldstart_waking", lambda name: False), \
                mock.patch.object(baton, "coldstart_wake_window",
                                  lambda name: False):
            self.assertFalse(baton.session_startup_wait(
                {"id": "ses_x", "offline": True, "backend": "b"}))


class ListSessionsStartupTest(StartupRunningBase):
    def list_sessions(self, session, queue=()):
        self.write_queue(list(queue))
        with mock.patch.object(baton, "fetch_all_sessions",
                               return_value=[session]), \
                mock.patch.object(baton, "active_session_ids",
                                  return_value=set()), \
                mock.patch.object(baton, "load_schedules", return_value=[]), \
                mock.patch.object(baton, "coldstart_waking",
                                  lambda name: name == "b"), \
                mock.patch.object(baton, "coldstart_wake_window",
                                  lambda name: False):
            return self.handler.list_sessions({"limit": ["50"]})

    def offline_session(self, sid="ses_a", backend="b"):
        return {"id": sid, "title": "A", "backend": backend, "offline": True,
                "location": {"directory": self.dir},
                "time": {"busy": 1000, "idle": 0, "updated": 1000}}

    def test_waking_session_is_active_without_stale_busy(self):
        out = self.list_sessions(self.offline_session())
        item = out["sessions"][0]
        self.assertTrue(item["active"])
        self.assertIsNone(item["busy"])
        self.assertFalse(item["stalled"])

    def test_queued_session_is_active(self):
        out = self.list_sessions(self.offline_session(backend="c"),
                                 queue=["ses_a"])
        self.assertTrue(out["sessions"][0]["active"])

    def test_asleep_session_is_not_active(self):
        out = self.list_sessions(self.offline_session(backend="c"))
        self.assertFalse(out["sessions"][0]["active"])


class StartupRunningUITest(unittest.TestCase):
    def test_wake_bar_stays_while_judged_running(self):
        # 実行中の判定は isActiveNow のまま、バーは起動中の案内を優先する。
        self.assertIn("const waking = !pendingNow && startupWaitNow();", SOURCE)
        self.assertIn(
            'if (waking) {\n'
            '      items.push({key: "__running", sig: "wake"',
            SOURCE)

    def test_offline_startup_does_not_fire_done_notification(self):
        self.assertIn("const running = !!data.running && !data.offline;", SOURCE)


if __name__ == "__main__":
    unittest.main()
