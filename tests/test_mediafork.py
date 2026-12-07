import base64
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

FILE_OBJ = {"data": base64.b64encode(b"PNGDATA").decode(),
            "mime": "image/png", "name": "a.png", "source": {"type": "inline"}}


class MediaMetaTest(unittest.TestCase):
    def test_attachment_meta(self):
        m = baton.attachment_meta(FILE_OBJ, 3)
        self.assertEqual(m, {"index": 3, "name": "a.png",
                             "mime": "image/png", "size": 7})

    def test_attachment_meta_broken(self):
        self.assertEqual(baton.attachment_meta(None, 0)["size"], 0)
        self.assertEqual(baton.attachment_meta({"data": "!!!"}, 1)["size"], 2)

    def test_list_messages_attachments(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {
            "data": [{"id": "m1", "type": "user", "text": "see",
                      "files": [FILE_OBJ]}]}
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.list_messages({"sessionID": ["ses_1"], "limit": ["10"]})
        finally:
            baton.oc_request = orig
        self.assertEqual(len(out["messages"]), 1)
        atts = out["messages"][0]["attachments"]
        self.assertEqual(len(atts), 1)
        self.assertEqual(atts[0]["name"], "a.png")
        self.assertFalse(out["running"])


class AttachmentRouteTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_content_ok(self):
        orig = baton.oc_request
        seen = {}
        def fake(method, path, body=None, timeout=120):
            seen["path"] = path
            return {"data": {"id": "m1", "type": "user",
                             "files": [FILE_OBJ]}}
        baton.oc_request = fake
        try:
            raw, mime, name = baton.attachment_content("ses_1", "msg_1", "0")
        finally:
            baton.oc_request = orig
        self.assertEqual(seen["path"], "/api/session/ses_1/message/msg_1")
        self.assertEqual((raw, mime, name), (b"PNGDATA", "image/png", "a.png"))

    def test_content_not_found(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {
            "data": {"id": "m1", "type": "user", "files": []}}
        try:
            with self.assertRaises(baton.RelayError) as ctx:
                baton.attachment_content("ses_1", "msg_1", "0")
            self.assertEqual(ctx.exception.status, 404)
        finally:
            baton.oc_request = orig

    def test_content_bad_index(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.attachment_content("ses_1", "msg_1", "xx")
        self.assertEqual(ctx.exception.status, 400)


class ForkTest(unittest.TestCase):
    def setUp(self):
        orig = baton.active_sessions
        baton.active_sessions = lambda: set()
        self.addCleanup(setattr, baton, "active_sessions", orig)

    def test_fork(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"id": "ses_2"}}
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_2", "trimmed": False})
        self.assertEqual(calls[0][1], "/api/session/ses_1/fork")

    def test_fork_bad_id(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        with self.assertRaises(baton.RelayError):
            handler.fork_session("bad id", None)

    def test_fork_before(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"id": "ses_9"}}
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.fork_session("ses_1", "msg_5")
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_9", "trimmed": False})
        self.assertEqual(calls[0], ("POST", "/api/session/ses_1/fork", {"before": "msg_5"}))


if __name__ == "__main__":
    unittest.main()
