import importlib.machinery
import importlib.util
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

ERR = {"type": "provider.quota", "message": "No balance", "status": 402}


def assistant_error(text=""):
    content = ([{"type": "text", "text": text}] if text else [])
    return {"type": "assistant", "id": "m1", "finish": "error",
            "model": {"id": "mx", "providerID": "p1"}, "content": content,
            "error": dict(ERR)}


def idle_error():
    return {"type": "idle", "id": "m2", "outcome": "failed", "error": dict(ERR)}


class ErrorEntryTest(unittest.TestCase):
    def test_assistant_error(self):
        e = baton.error_entry(assistant_error())
        self.assertEqual(e["role"], "error")
        self.assertIn("402", e["text"])
        self.assertIn("mx", e["text"])
        self.assertIn("No balance", e["text"])

    def test_idle_failed(self):
        e = baton.error_entry(idle_error())
        self.assertEqual(e["role"], "error")

    def test_ignored(self):
        self.assertIsNone(baton.error_entry(None))
        self.assertIsNone(baton.error_entry({"type": "assistant", "finish": "stop",
                                             "content": [{"type": "text", "text": "ok"}]}))
        self.assertIsNone(baton.error_entry({"type": "assistant", "finish": "tool-calls",
                                             "content": [], "error": dict(ERR)}))
        self.assertIsNone(baton.error_entry({"type": "idle", "outcome": "succeeded"}))
        self.assertIsNone(baton.error_entry({"type": "idle", "outcome": "failed"}))

    def test_aborted_is_not_failure(self):
        aborted = {"type": "aborted", "message": "Step interrupted"}
        self.assertIsNone(baton.error_entry(
            {"type": "assistant", "id": "m", "finish": "error", "content": [],
             "model": {"id": "hy4-flash"}, "error": dict(aborted)}))
        self.assertIsNone(baton.error_entry(
            {"type": "idle", "id": "m", "outcome": "failed", "error": dict(aborted)}))
        # 本物の失敗はそのまま表示する。
        real = {"type": "provider.quota", "message": "No balance", "status": 429}
        entry = baton.error_entry(
            {"type": "assistant", "id": "m", "finish": "error", "content": [],
             "model": {"id": "hy4-flash"}, "error": dict(real)})
        self.assertIsNotNone(entry)
        self.assertIn("hy4-flash", entry["text"])

    def test_dedupe_adjacent(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": [
            {"type": "user", "id": "u", "text": "hi"},
        ]}
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.list_messages({"sessionID": ["ses_1"], "limit": ["10"]})
            self.assertEqual([m["role"] for m in out["messages"]], ["user"])
        finally:
            baton.oc_request = orig


class ListErrorTest(unittest.TestCase):
    def run_list(self, messages):
        orig = baton.oc_request
        seen = {}

        def fake(method, path, body=None, timeout=120):
            copied = []
            for m in messages:
                item = dict(m)
                key = (item.get("type"), item.get("id"))
                seen[key] = seen.get(key, 0) + 1
                if seen[key] > 1:
                    item["id"] = item.get("id", "") + "_" + str(seen[key])
                copied.append(item)
            return {"data": copied, "cursor": {}}

        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            return handler.list_messages({"sessionID": ["ses_1"], "limit": ["10"]})
        finally:
            baton.oc_request = orig

    def test_pair_deduped(self):
        out = self.run_list([
            idle_error(),
            assistant_error(),
            {"type": "user", "id": "u", "text": "hi"}
        ])
        roles = [m["role"] for m in out["messages"]]
        self.assertEqual(roles, ["user", "error"])

    def test_repeated_failures_both_shown(self):
        out = self.run_list([
            idle_error(),
            assistant_error(),
            {"type": "user", "id": "u2", "text": "b"},
            idle_error(),
            assistant_error(),
            {"type": "user", "id": "u1", "text": "a"}
        ])
        roles = [m["role"] for m in out["messages"]]
        self.assertEqual(roles, ["user", "error", "user", "error"])


class ForkEmptyTest(unittest.TestCase):
    def setUp(self):
        baton._MESSAGES_FULL_AT.clear()
        orig = baton.active_sessions
        baton.active_sessions = lambda: set()
        self.addCleanup(setattr, baton, "active_sessions", orig)

    def test_empty_falls_back_to_new(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            if path.endswith("/fork"):
                raise baton.RelayError("Cannot fork empty session: ses_1", 400)
            if path == "/api/session/ses_1":
                return {"data": {"id": "ses_1", "title": "T",
                                  "location": {"directory": "/tmp/x"}}}
            if path == "/api/session":
                return {"data": {"id": "ses_2"}}
            raise AssertionError(path)
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig
        self.assertEqual(out["sessionID"], "ses_2")
        self.assertTrue(out["fresh"])

    def test_other_error_reraises(self):
        orig = baton.oc_request
        baton.oc_request = lambda *a, **k: (_ for _ in ()).throw(baton.RelayError("busy", 409))
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            with self.assertRaises(baton.RelayError):
                handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig


if __name__ == "__main__":
    unittest.main()
