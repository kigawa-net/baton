import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_tail_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_tail_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}


class TailMessagesTest(unittest.TestCase):
    def _run(self, query):
        calls = []

        def fake_oc(method, path, body=None, timeout=120.0):
            calls.append(path)
            if "cursor=" in path:
                return {"data": [{"id": "old", "type": "user", "text": "old"}],
                        "cursor": {"next": "c1"}}
            return {"data": [{"id": "m2", "type": "user", "text": "hi"}],
                    "cursor": {"next": "c1"}}

        original = mod.oc_request
        mod.oc_request = fake_oc
        try:
            result = mod.Handler.list_messages(None, query)
        finally:
            mod.oc_request = original
        return calls, result

    def test_tail_uses_single_page(self):
        calls, result = self._run({"sessionID": ["ses_TEST"], "limit": ["15"], "tail": ["1"]})
        message_calls = [p for p in calls if p.startswith("/api/session/ses_TEST/message?")]
        self.assertEqual(len(message_calls), 1)
        self.assertEqual([m["role"] for m in result["messages"]], ["user"])
        self.assertEqual(result["messages"][0]["text"], "hi")

    def test_full_pages_through(self):
        calls, _ = self._run({"sessionID": ["ses_TEST"], "limit": ["15"]})
        message_calls = [p for p in calls if p.startswith("/api/session/ses_TEST/message?")]
        self.assertGreater(len(message_calls), 1)

    def test_tail_truncated_flag_from_raw_page(self):
        # ツール実行だけの assistant は display から消えるため、render 後の
        # 発言が 0 件でも生ページが limit に達していれば古い履歴が残っている。
        raw = [{"id": "a2", "type": "assistant",
                "content": [{"type": "tool", "name": "bash",
                             "state": {"status": "running"}}]},
               {"id": "a1", "type": "assistant",
                "content": [{"type": "tool", "name": "read",
                             "state": {"status": "completed"}}]}]

        def fake_oc(method, path, body=None, timeout=120.0):
            if "/message" in path:
                return {"data": raw, "cursor": {"next": "c1"}}
            return {"data": {}}

        original_oc = mod.oc_request
        original_active = mod.active_session_ids
        mod.active_session_ids = lambda: set()
        mod.oc_request = fake_oc
        try:
            full = mod.Handler.list_messages(
                None, {"sessionID": ["ses_TRUNC_FULL"], "limit": ["2"], "tail": ["1"]})
            short = mod.Handler.list_messages(
                None, {"sessionID": ["ses_TRUNC_SHORT"], "limit": ["5"], "tail": ["1"]})
        finally:
            mod.oc_request = original_oc
            mod.active_session_ids = original_active
        self.assertEqual(full["messages"], [])
        self.assertTrue(full["truncated"])
        self.assertFalse(short["truncated"])


class TailPollWiringTest(unittest.TestCase):
    def test_pending_check_uses_tail(self):
        self.assertIn('tail = bool((query.get("tail") or [""])[0])', SOURCE)
        self.assertIn("&limit=15&tail=1", SOURCE)


if __name__ == "__main__":
    unittest.main()
