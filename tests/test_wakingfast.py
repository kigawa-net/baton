import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_waking", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_waking", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


def make_patch(calls):
    stack = [
        mock.patch.object(baton, "coldstart_is_target", lambda n: True),
        mock.patch.object(baton, "backend_conn", lambda b: {"url": "http://x"}),
        mock.patch.object(
            baton, "_oc_request_to",
            lambda conn, method, path, body=None, timeout=120:
            (_ for _ in ()).throw(AssertionError("should not connect"))),
    ]
    for p in stack:
        p.start()
        stack and None
    return stack


class WakingFastTest(unittest.TestCase):
    """起動進行中の pod への表示GETを、TCP ごと待たせない（95秒固まりの実測）。"""

    def setUp(self):
        baton._wake_tried.clear() if hasattr(baton, "_wake_tried") else None

    def test_get_while_waking_fails_fast(self):
        calls = []
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "coldstart_waking", lambda n: True),
            mock.patch.object(baton, "coldstart_wake_window", lambda n: True),
            mock.patch.object(baton, "coldstart_pod_up", lambda n, timeout=3: False),
            mock.patch.object(baton, "coldstart_wake_async", lambda n: None),
            mock.patch.object(baton, "backend_conn", lambda b: {"url": "http://x"}),
            mock.patch.object(baton, "_oc_request_to",
                              lambda *a, **k: calls.append(a) or {"data": {}}),
            mock.patch.object(baton, "read_service",
                              return_value=("http://x", "u", "p")),
            mock.patch.object(baton, "load_backends", return_value=None),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(baton.RelayError) as caught:
            baton.coldstart_request("rpgcore", {"url": "http://x"}, "GET",
                                    "/api/session/ses_x/message", None, 30)
        self.assertTrue(caught.exception.extra.get("waking"))
        self.assertEqual(calls, [])  # 接続しに行かない

    def test_post_while_waking_fails_fast(self):
        # 送信も起動中は即 waking を返す（接続すると2分固まる実測）。
        # 送信が失われないのは、クライアントの自動再試行（10分上限）が担う。
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "coldstart_waking", lambda n: True),
            mock.patch.object(baton, "coldstart_wake_window", lambda n: True),
            mock.patch.object(baton, "coldstart_pod_up", lambda n, timeout=3: False),
            mock.patch.object(baton, "coldstart_wake_async", lambda n: None),
            mock.patch.object(baton, "backend_conn", lambda b: {"url": "http://x"}),
            mock.patch.object(baton, "_oc_request_to",
                              lambda *a, **k: (_ for _ in ()).throw(
                                  AssertionError("should not connect"))),
            mock.patch.object(baton, "read_service",
                              return_value=("http://x", "u", "p")),
            mock.patch.object(baton, "load_backends", return_value=None),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(baton.RelayError) as caught:
            baton.coldstart_request("rpgcore", {"url": "http://x"}, "POST",
                                    "/api/session/ses_x/message", {"text": "t"}, 30)
        self.assertTrue(caught.exception.extra.get("waking"))

    def test_get_when_not_waking_connects(self):
        calls = []
        stack = [
            mock.patch.object(baton, "coldstart_is_target", lambda n: True),
            mock.patch.object(baton, "coldstart_waking", lambda n: False),
            mock.patch.object(baton, "backend_conn", lambda b: {"url": "http://x"}),
            mock.patch.object(baton, "_oc_request_to",
                              lambda conn, method, path, body=None, timeout=120:
                              calls.append(path) or {"data": {}}),
            mock.patch.object(baton, "read_service",
                              return_value=("http://x", "u", "p")),
            mock.patch.object(baton, "load_backends", return_value=None),
            mock.patch.object(baton, "wake_wanted", return_value=False),
            mock.patch.object(baton, "coldstart_begin_request", lambda n: None),
            mock.patch.object(baton, "coldstart_end_request", lambda n: None),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        out = baton.coldstart_request("rpgcore", {"url": "http://x"}, "GET",
                                      "/api/session/ses_x/message", None, 30)
        self.assertEqual(out, {"data": {}})
        self.assertEqual(calls, ["/api/session/ses_x/message"])


class WakingFastWiringTest(unittest.TestCase):
    def test_short_circuit_in_coldstart_request(self):
        self.assertIn("coldstart_waking(name) or coldstart_wake_window(name)):", SOURCE)


if __name__ == "__main__":
    unittest.main()
