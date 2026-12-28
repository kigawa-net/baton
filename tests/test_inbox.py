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

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
import tempfile
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


def make_handler():
    handler = object.__new__(baton.Handler)
    handler.server = SimpleNamespace(directory="/tmp")
    return handler


class InboxTest(unittest.TestCase):
    def test_list_mapping(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": [
            {"id": "msg_1", "type": "user", "delivery": "steer",
             "time": {"created": 1000}, "payload": {"text": "hi"}},
            {"id": "msg_2", "type": "user",
             "time": {"created": 2000}, "payload": {}},
            "broken",
        ]}
        try:
            out = baton.session_inbox("ses_1")
        finally:
            baton.oc_request = orig
        self.assertEqual(out["sessionID"], "ses_1")
        self.assertEqual(len(out["inbox"]), 2)
        self.assertEqual(out["inbox"][0]["delivery"], "steer")
        self.assertEqual(out["inbox"][0]["created"], 1000)
        self.assertEqual(out["inbox"][1]["text"], "")

    def test_list_bad_session(self):
        with self.assertRaises(baton.RelayError):
            baton.session_inbox("bad id")

    def test_delete(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path))
            return None
        baton.oc_request = fake
        try:
            out = baton.delete_inbox_item("ses_1", "msg_abc-123")
        finally:
            baton.oc_request = orig
        self.assertTrue(out["ok"])
        self.assertEqual(calls, [("DELETE", "/api/session/ses_1/inbox/msg_abc-123")])

    def test_delete_bad_id(self):
        with self.assertRaises(baton.RelayError):
            baton.delete_inbox_item("ses_1", "../x")
        with self.assertRaises(baton.RelayError):
            baton.delete_inbox_item("ses_1", "")

    def test_messages_include_inbox_count(self):
        orig = baton.oc_request

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session/ses_1/message"):
                return {"data": []}
            if path == "/api/session/ses_1/inbox":
                return {"data": [{"id": "m1"}]}
            raise AssertionError("unexpected: " + path)
        baton.oc_request = fake
        try:
            out = make_handler().list_messages({"sessionID": ["ses_1"], "limit": ["10"]})
        finally:
            baton.oc_request = orig
        self.assertEqual(out["inbox"], 1)

    def test_messages_survive_inbox_failure(self):
        orig = baton.oc_request

        def fake(method, path, body=None, timeout=120):
            if path.startswith("/api/session/ses_1/message"):
                return {"data": [{"type": "user", "id": "u1", "text": "hi"}]}
            raise baton.RelayError("down", 503)
        baton.oc_request = fake
        try:
            out = make_handler().list_messages({"sessionID": ["ses_1"], "limit": ["10"]})
        finally:
            baton.oc_request = orig
        self.assertIsNone(out["inbox"])
        self.assertEqual(len(out["messages"]), 1)


class ResendTest(unittest.TestCase):
    def test_resend_flow(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path))
            if path == "/api/session/ses_1/inbox":
                return {"data": [{"id": "msg_a", "type": "user",
                                   "time": {"created": 1000},
                                   "payload": {"text": "hello again"}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            if path == "/api/session/ses_1/interrupt":
                return {"data": {"interrupted": False}}
            if path == "/api/session/ses_1/inbox/msg_a":
                return None
            if path == "/api/session/ses_1/prompt":
                self.assertEqual(body["text"], "hello again")
                self.assertEqual(body.get("delivery"), "queue")
                return {"data": {"id": "msg_new"}}
            raise AssertionError("unexpected: " + path)
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.resend_inbox_item("ses_1", "msg_a")
        finally:
            baton.oc_request = orig
        self.assertEqual(out["sessionID"], "ses_1")
        self.assertEqual(out["itemID"], "msg_new")
        self.assertIn(("POST", "/api/session/ses_1/interrupt", None), [(c[0], c[1], c[2] if len(c) > 2 else None) for c in calls])

    def test_resend_missing(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": []}
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            with self.assertRaises(baton.RelayError) as ctx:
                handler.resend_inbox_item("ses_1", "msg_nope")
            self.assertEqual(ctx.exception.status, 404)
        finally:
            baton.oc_request = orig

    def test_resend_empty_text(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": [
            {"id": "msg_a", "type": "user", "time": {"created": 1000}, "payload": {"text": "  "}}]}
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            with self.assertRaises(baton.RelayError):
                handler.resend_inbox_item("ses_1", "msg_a")
        finally:
            baton.oc_request = orig

    def test_resend_with_delivery(self):
        orig = baton.oc_request
        seen = {}

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            if path == "/api/session/ses_1/inbox":
                return {"data": [{"id": "msg_a", "type": "user",
                                   "time": {"created": 1000},
                                   "payload": {"text": "hi"}}]}
            if path == "/api/session/ses_1/interrupt":
                return {"data": {"interrupted": False}}
            if path == "/api/session/ses_1/inbox/msg_a":
                return None
            if path == "/api/session/ses_1/prompt":
                seen["delivery"] = (body or {}).get("delivery")
                return {"data": {"id": "msg_new"}}
            raise AssertionError("unexpected: " + path)
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            handler.resend_inbox_item("ses_1", "msg_a", "steer")
        finally:
            baton.oc_request = orig
        self.assertEqual(seen["delivery"], "steer")

    def test_resend_bad_delivery(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        with self.assertRaises(baton.RelayError):
            handler.resend_inbox_item("ses_1", "msg_a", "bogus")


if __name__ == "__main__":
    unittest.main()
