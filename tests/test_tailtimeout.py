import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_tailtimeout", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_tailtimeout", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)
baton.ROUTING_PERSIST = False


class TailTimeoutTest(unittest.TestCase):
    """tail ポーリングの上流待ちを12秒に短くする（朝の窓で30秒超92件の実測）。

    上流停滞時は30秒ではなく12秒で諦めて、表示は古いままで再試行になる。"""

    def setUp(self):
        baton.active_cache_invalidate()
        baton.inbox_cache_invalidate()

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_tail_poll_uses_short_timeout(self):
        seen = []

        def fake(method, path, body=None, timeout=120):
            seen.append((path, timeout))
            if path.startswith("/api/session/active"):
                return {"data": {}}
            if "/message" in path:
                return {"data": [{"id": "m1", "type": "user", "text": "hi",
                                  "payload": {"text": "hi"},
                                  "time": {"created": 1000}}]}
            if path.endswith("/inbox"):
                return {"data": []}
            raise AssertionError(f"unexpected: {path}")

        with mock.patch.object(baton, "oc_request", fake), \
                mock.patch.object(baton, "session_has_live_work", lambda sid: False):
            out = self.handler().list_messages(
                {"sessionID": ["ses_a"], "limit": ["15"], "tail": ["1"]})
        tail_calls = [t for p, t in seen if "/message" in p]
        self.assertEqual(tail_calls, [12.0])
        self.assertTrue(out["messages"])

    def test_full_fetch_keeps_long_timeout(self):
        seen = []

        def fake(method, path, body=None, timeout=120):
            seen.append((path, timeout))
            if path.startswith("/api/session/active"):
                return {"data": {}}
            if "/message" in path:
                return {"data": [{"id": "m1", "type": "user", "text": "hi",
                                  "payload": {"text": "hi"},
                                  "time": {"created": 1000}}]}
            if path.endswith("/inbox"):
                return {"data": []}
            raise AssertionError(f"unexpected: {path}")

        with mock.patch.object(baton, "oc_request", fake), \
                mock.patch.object(baton, "session_has_live_work", lambda sid: False):
            self.handler().list_messages({"sessionID": ["ses_a"], "limit": ["100"]})
        msg_calls = [t for p, t in seen if "/message" in p]
        self.assertEqual(msg_calls, [30])  # 全件取り直しの先頭ページは従来どおり


class TailTimeoutWiringTest(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("TAIL_TIMEOUT = 12.0", SOURCE)
        self.assertIn("timeout=TAIL_TIMEOUT", SOURCE)


if __name__ == "__main__":
    unittest.main()
