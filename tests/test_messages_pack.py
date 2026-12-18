import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_pack_mod", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_pack_mod", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

SID = "ses_packtest0000000000000000000000"


def messages(count):
    out = []
    for i in range(count):
        if i % 2 == 0:
            out.append({"id": f"msg_{i:03d}", "type": "user", "text": f"質問{i}",
                        "time": {"created": 1700000000000 + i}, "files": []})
        else:
            out.append({"id": f"msg_{i:03d}", "type": "assistant",
                        "content": [{"type": "text", "text": f"回答{i}"}],
                        "time": {"created": 1700000000000 + i}})
    return list(reversed(out))  # 新しい順


class MessagesPackTest(unittest.TestCase):
    def setUp(self):
        baton._MESSAGES_FULL_AT.clear()
        baton.MESSAGE_CACHE.clear()
        baton._MESSAGES_PACK.clear()
        self.original = baton.oc_request
        self.count = 4

    def tearDown(self):
        baton.oc_request = self.original

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def use_backend(self):
        def fake(method, path, body=None, timeout=120.0):
            if "/message" in path:
                return {"data": messages(self.count)}  # self を見て件数変更に追随する
            if path == "/api/session/active":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake

    def query(self):
        return {"sessionID": [SID], "limit": ["100"]}

    def test_first_view_builds_and_second_reuses_pack(self):
        self.use_backend()
        handler = self.handler()
        payload, pack = handler.messages_view(self.query(), packed=True)
        self.assertIsNotNone(payload)  # 初回は作り直す
        self.assertIsNotNone(pack)
        payload2, pack2 = handler.messages_view(self.query(), packed=True)
        self.assertIsNone(payload2)  # 2回目は使っている
        self.assertIs(pack2, pack)

    def test_pack_is_rebuilt_when_messages_change(self):
        self.use_backend()
        handler = self.handler()
        _payload, pack = handler.messages_view(self.query(), packed=True)
        self.count = 6  # 会話が増えた
        payload2, pack2 = handler.messages_view(self.query(), packed=True)
        self.assertIsNotNone(payload2)  # 中身が変わったので作り直す
        self.assertIsNot(pack2, pack)
        self.assertNotEqual(pack2["etag"], pack["etag"])

    def test_pack_is_rebuilt_when_running_state_changes(self):
        self.use_backend()
        handler = self.handler()
        _payload, pack = handler.messages_view(self.query(), packed=True)
        original = baton.active_session_ids
        baton.active_session_ids = lambda: {SID}
        try:
            payload2, pack2 = handler.messages_view(self.query(), packed=True)
        finally:
            baton.active_session_ids = original
        self.assertIsNotNone(payload2)
        self.assertNotEqual(pack2["etag"], pack["etag"])

    def test_list_messages_path_always_builds(self):
        # 毎回作り直す経路（テスト・裏の確認）はキャッシュを参照しない
        self.use_backend()
        handler = self.handler()
        first = handler.list_messages(self.query())
        second = handler.list_messages(self.query())
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual([m["id"] for m in first["messages"]][:1],
                         [m["id"] for m in second["messages"]][:1])

    def test_page_limit_is_wider_than_one_hundred(self):
        self.assertEqual(baton.message_page_max(), baton.MESSAGE_PAGE_MAX)
        self.assertEqual(baton.MESSAGE_PAGE_MAX, 200)
        baton.shrink_message_page_limit()
        try:
            self.assertEqual(baton.message_page_max(), baton.MESSAGE_PAGE_FLOOR)
        finally:
            baton._MESSAGE_PAGE_LIMIT["value"] = baton.MESSAGE_PAGE_MAX

    def test_narrow_backend_falls_back_once(self):
        baton._MESSAGE_PAGE_LIMIT["value"] = baton.MESSAGE_PAGE_MAX
        calls = []

        def fake(method, path, body=None, timeout=120.0):
            calls.append(path)
            if "limit=200" in path:
                raise baton.RelayError("Expected a value less than or equal to 100 at [\"limit\"]", 400)
            if "/message" in path:
                return {"data": messages(2)}
            raise AssertionError(path)

        baton.oc_request = fake
        try:
            out = baton.fetch_session_messages(SID, baton.MESSAGE_PAGE_MAX)
        finally:
            original = baton._MESSAGE_PAGE_LIMIT["value"]
            baton._MESSAGE_PAGE_LIMIT["value"] = baton.MESSAGE_PAGE_MAX
        self.assertTrue(out)  # 古い OpenCode でも読み込める
        self.assertTrue(any("limit=100" in p for p in calls))
        # 以降は 100 のまま（毎回 400 を受けない）
        self.assertEqual(original, baton.MESSAGE_PAGE_FLOOR)


if __name__ == "__main__":
    unittest.main()
