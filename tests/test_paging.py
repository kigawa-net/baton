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


def make_session(sid, updated=0):
    return {"id": sid, "time": {"busy": 0, "idle": 0, "updated": updated},
            "location": {}, "archived": False}


class SessionPagingTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_paginates_all_pages(self):
        calls = []

        def fake_oc(method, path, body=None, timeout=120):
            calls.append(path)
            if path.startswith("/api/session?"):
                if "cursor=" in path:
                    return {"data": [make_session("ses_2")], "cursor": {}}
                return {"data": [make_session("ses_1")],
                        "cursor": {"next": "tok123"}}
            if path == "/api/session/active":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")

        orig = baton.oc_request
        baton.oc_request = fake_oc
        try:
            out = self.handler().list_sessions({})
        finally:
            baton.oc_request = orig
        self.assertEqual([s["id"] for s in out["sessions"]], ["ses_1", "ses_2"])
        self.assertTrue(any("cursor=tok123" in p for p in calls))

    def test_stops_without_cursor(self):
        def fake_oc(method, path, body=None, timeout=120):
            if path.startswith("/api/session?"):
                return {"data": [make_session("ses_1")], "cursor": {}}
            if path == "/api/session/active":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")

        orig = baton.oc_request
        baton.oc_request = fake_oc
        try:
            out = self.handler().list_sessions({})
        finally:
            baton.oc_request = orig
        self.assertEqual([s["id"] for s in out["sessions"]], ["ses_1"])

    def test_page_cap(self):
        def fake_oc(method, path, body=None, timeout=120):
            if path.startswith("/api/session?"):
                return {"data": [make_session("ses_x")], "cursor": {"next": "tok"}}
            if path == "/api/session/active":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")

        orig = baton.oc_request
        baton.oc_request = fake_oc
        try:
            out = self.handler().list_sessions({})
        finally:
            baton.oc_request = orig
        # 初回 + 上限ページ分で打ち止め
        self.assertEqual(len(out["sessions"]), 1 + baton.SESSION_MAX_PAGES)


class MessagePagingTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_message_paginates_and_dedupes(self):
        paths = []

        def fake(method, path, body=None, timeout=120):
            paths.append(path)
            if "cursor=tok2" in path:
                return {"data": [{"type": "user", "id": "m3", "text": "old"}]}
            if "cursor=tok1" in path:
                return {"data": [{"type": "user", "id": "m2", "text": "mid"},
                                 {"type": "user", "id": "m1", "text": "dup"}],
                        "cursor": {"next": "tok2"}}
            return {"data": [{"type": "user", "id": "m1", "text": "dup"},
                             {"type": "user", "id": "m4", "text": "new"}],
                    "cursor": {"next": "tok1"}}

        orig = baton.oc_request
        baton.oc_request = fake
        try:
            out = self.handler().list_messages({"sessionID": ["ses_1"], "limit": ["2"]})
        finally:
            baton.oc_request = orig
        self.assertEqual([m["id"] for m in out["messages"]], ["m3", "m2", "m4", "m1"])
        self.assertTrue(any("cursor=tok1" in p for p in paths))
        self.assertTrue(any("cursor=tok2" in p for p in paths))

    def test_message_page_cap(self):
        seq = [0]

        def fake(method, path, body=None, timeout=120):
            seq[0] += 1
            return {"data": [{"type": "user", "id": "m" + str(seq[0])}],
                    "cursor": {"next": "tok" + str(seq[0])}}

        orig = baton.oc_request
        baton.oc_request = fake
        try:
            out = self.handler().list_messages({"sessionID": ["ses_1"]})
        finally:
            baton.oc_request = orig
        self.assertEqual(len(out["messages"]), 1 + baton.MESSAGE_MAX_PAGES)


if __name__ == "__main__":
    unittest.main()
