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


def make_session(sid, updated=0):
    return {"id": sid, "time": {"busy": 0, "idle": 0, "updated": updated},
            "location": {}, "archived": False}


class SessionPagingTest(unittest.TestCase):
    def setUp(self):
        # 一覧のキャッシュ（20秒）がテスト間で共有されないようにする。
        baton.invalidate_sessions_cache()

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
    def setUp(self):
        baton.MESSAGE_CACHE.clear()
        baton._MESSAGES_FULL_AT.clear()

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

class MessageCacheTest(unittest.TestCase):
    def setUp(self):
        baton._MESSAGES_FULL_AT.clear()
        baton.MESSAGE_CACHE.clear()

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def _run(self, pages):
        """pages: 呼び出し順のページ列（cursor 無しの呼び出しに先頭から返す）。"""
        calls = []

        def fake(method, path, body=None, timeout=120):
            if "/message?" in path:
                calls.append(path)
            for needle, page in pages:
                if needle and needle in path:
                    return page
            return pages[0][1]

        orig = baton.oc_request
        baton.oc_request = fake
        try:
            out = self.handler().list_messages({"sessionID": ["ses_1"], "limit": ["100"]})
        finally:
            baton.oc_request = orig
        return out, calls

    def test_second_call_fetches_head_only(self):
        head1 = {"data": [{"type": "user", "id": "m2", "text": "b"},
                          {"type": "user", "id": "m1", "text": "a"}],
                 "cursor": {"next": "tok1"}}
        tail = {"data": [{"type": "user", "id": "m0", "text": "z"}], "cursor": {}}
        first, calls1 = self._run([("", head1), ("cursor=tok1", tail)])
        self.assertEqual([m["id"] for m in first["messages"]], ["m0", "m1", "m2"])
        self.assertEqual(len(calls1), 2)

        # 2回目は先頭ページだけ（m2 が既知なので差分）。
        baton.MESSAGE_CACHE.clear()
        self._run([("", head1), ("cursor=tok1", tail)])
        head2 = {"data": [{"type": "user", "id": "m3", "text": "c"},
                          {"type": "user", "id": "m2", "text": "b"}],
                 "cursor": {"next": "tok9"}}
        second, calls2 = self._run([("", head2), ("cursor=tok1", tail), ("cursor=tok9", tail)])
        self.assertEqual([m["id"] for m in second["messages"]], ["m0", "m1", "m2", "m3"])
        self.assertEqual(len(calls2), 1)

    def test_full_refetch_when_head_unknown(self):
        head1 = {"data": [{"type": "user", "id": "m2", "text": "b"}],
                 "cursor": {"next": "tok1"}}
        tail = {"data": [{"type": "user", "id": "m1", "text": "a"}], "cursor": {}}
        self._run([("", head1), ("cursor=tok1", tail)])
        other = {"data": [{"type": "user", "id": "n9", "text": "x"}],
                 "cursor": {"next": "tokA"}}
        other_tail = {"data": [{"type": "user", "id": "n8", "text": "y"}], "cursor": {}}
        out, calls = self._run([("", other), ("cursor=tokA", other_tail), ("cursor=tok1", tail)])
        self.assertEqual([m["id"] for m in out["messages"]], ["n8", "n9"])
        self.assertGreaterEqual(len(calls), 2)

    def test_single_page_replaces_cache(self):
        head1 = {"data": [{"type": "user", "id": "m2", "text": "b"}],
                 "cursor": {"next": "tok1"}}
        tail = {"data": [{"type": "user", "id": "m1", "text": "a"}], "cursor": {}}
        self._run([("", head1), ("cursor=tok1", tail)])
        shorter = {"data": [{"type": "user", "id": "m9", "text": "only"}], "cursor": {}}
        out, _ = self._run([("", shorter)])
        self.assertEqual([m["id"] for m in out["messages"]], ["m9"])

    def test_revert_drops_cache(self):
        cache = baton.MESSAGE_CACHE
        cache["ses_1"] = {"messages": [], "ids": set(), "at": 0}
        handler = self.handler()
        orig = baton.oc_request
        baton.oc_request = lambda *a, **k: {}
        try:
            handler.revert_clear("ses_1")
        finally:
            baton.oc_request = orig
        self.assertNotIn("ses_1", cache)


if __name__ == "__main__":
    unittest.main()
