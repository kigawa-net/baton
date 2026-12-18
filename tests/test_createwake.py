import importlib.machinery
import importlib.util
import pathlib
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_createwake", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_createwake", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)
baton.ROUTING_PERSIST = False


class CreateWakeTest(unittest.TestCase):
    """pod の起動は裏側（スレッド）で進める。リクエストは waking を即返す。

    UI の自動再試行（10分上限）と送信待ち（send-queue）が、pod が上がった
    時点で作成・送信を進める。"""

    def setUp(self):
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["waking"].clear()
            baton.COLDSTART["wakeWindow"].clear()
        baton.active_cache_invalidate()

    def patch_success(self, calls):
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "backend_conn", lambda b: {"url": "http://x"}),
            mock.patch.object(baton, "_oc_request_to",
                              lambda conn, method, path, body=None, timeout=120:
                              calls.append(path) or {"data": {"id": "ses_new"}}),
            mock.patch.object(baton, "read_service",
                              return_value=("http://x", "u", "p")),
            mock.patch.object(baton, "load_backends", return_value=None),
            mock.patch.object(baton, "wake_wanted", return_value=False),
            mock.patch.object(baton, "coldstart_begin_request", lambda n: None),
            mock.patch.object(baton, "coldstart_end_request", lambda n: None),
            mock.patch.object(baton, "coldstart_mark", lambda n: None),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)

    def test_create_kicks_async_wake(self):
        # 作成の起動待ちも裏側で進める。リクエストは待たずに waking を返す。
        kicks = []

        def fake_wake_async(name):
            kicks.append(name)

        calls = []
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "backend_conn", lambda b: {"url": "http://x"}),
            # 最初の接続は拒否される（pod が止まっている）
            mock.patch.object(baton, "_oc_request_to",
                              lambda conn, method, path, body=None, timeout=120:
                              (_ for _ in ()).throw(
                                  baton.RelayError("接続できません", 503))),
            mock.patch.object(baton, "read_service",
                              return_value=("http://x", "u", "p")),
            mock.patch.object(baton, "load_backends", return_value=None),
            mock.patch.object(baton, "wake_wanted", return_value=False),
            mock.patch.object(baton, "coldstart_begin_request", lambda n: None),
            mock.patch.object(baton, "coldstart_end_request", lambda n: None),
            mock.patch.object(baton, "coldstart_mark", lambda n: None),
            mock.patch.object(baton, "coldstart_wake_async", fake_wake_async),
            mock.patch.object(baton, "wake_mark_tried", lambda *a, **k: None),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(baton.RelayError) as caught:
            baton.coldstart_request("main", {"url": "http://x"}, "POST",
                                    "/api/session", {"directory": "/tmp"}, 120)
        self.assertEqual(kicks, ["main"])
        self.assertTrue(caught.exception.extra.get("waking"))

    def test_window_short_circuits_create(self):
        # 起動窓がある間は接続しに行かず waking を即返す
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["wakeWindow"]["rpgcore"] = time.time()
        calls = []
        self.patch_success(calls)
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "coldstart_pod_up", lambda n, timeout=3: False),
            mock.patch.object(baton, "coldstart_wake_async", lambda n: None),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(baton.RelayError) as caught:
            baton.coldstart_request("rpgcore", {"url": "http://x"}, "POST",
                                    "/api/session", {"directory": "/tmp"}, 120)
        self.assertTrue(caught.exception.extra.get("waking"))
        self.assertEqual(calls, [])

    def test_window_clears_when_pod_is_up(self):
        # 窓の間に pod が上がったら、そのまま処理を続ける（作られる）
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["wakeWindow"]["rpgcore"] = time.time()
        calls = []
        self.patch_success(calls)
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "coldstart_pod_up", lambda n, timeout=3: True),
            mock.patch.object(baton, "coldstart_mark",
                              lambda n: baton.COLDSTART["wakeWindow"].pop(n, None)),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        out = baton.coldstart_request("rpgcore", {"url": "http://x"}, "POST",
                                      "/api/session", {"directory": "/tmp"}, 120)
        self.assertEqual(out, {"data": {"id": "ses_new"}})
        self.assertEqual(calls, ["/api/session"])

    def test_mark_clears_window(self):
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["wakeWindow"]["main"] = time.time()
        baton.coldstart_mark("main")
        self.assertFalse(baton.coldstart_wake_window("main"))

    def test_window_expires(self):
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["wakeWindow"]["main"] = time.time() - baton.COLDSTART_WAKE_WINDOW - 1
        self.assertFalse(baton.coldstart_wake_window("main"))

    def test_wiring(self):
        self.assertIn("coldstart_wake_async(name)", SOURCE)
        self.assertIn('"/api/session"', SOURCE)


if __name__ == "__main__":
    unittest.main()
