import importlib.machinery
import importlib.util
import re
import threading
import time
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_send_integrity", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_send_integrity", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton.PROMPT_IDS.clear()
baton._limit_cache = {"at": 0.0, "limits": None}
baton.PROMPT_IDS_WAIT = 5.0  # テストで待ちすぎない

LIMIT_TEXT = "[429] monthly usage limit reached"
BLOCK_TEXT = "the provider blocked the response"
PLAIN = {"type": "assistant", "id": "msg_a", "finish": "stop",
         "content": [{"type": "text", "text": "ok"}],
         "time": {"created": int(time.time() * 1000)}}


class FakeOC:
    """最小の偽 OpenCode。送信の成否とモデル切替を記録する。"""

    def __init__(self, prompt_results=None, models=None, active=("ses_1",),
                 messages=None):
        # prompt_results: POST /prompt の応答キュー。RelayError ならそのまま送出。
        self.prompt_results = list(prompt_results or [{"data": {"id": "msg_ok"}}])
        self.models = models if models is not None else [
            {"providerID": "go", "id": "m1"},
            {"providerID": "p2", "id": "m2"},
        ]
        self.active = list(active)
        self.messages = messages if messages is not None else {"ses_1": [PLAIN]}
        self.prompts = []
        self.switches = []
        self.interrupts = 0
        self.created = []
        self.deleted = []
        self.current_model = {"providerID": "go", "id": "m1"}

    def fail_prompt_with(self, error):
        self.prompt_results = [error]

    def __call__(self, method, path, body=None, timeout=120):
        if path == "/api/session/active":
            return {"data": {sid: {} for sid in self.active}}
        if path.startswith("/api/session?") or path == "/api/project":
            return {"data": [{"id": "ses_1", "directory": "/tmp"}]}
        if path == "/api/model":
            return {"data": [dict(m) for m in self.models]}
        if path == "/api/config":
            return []
        if path == "/api/session" and method == "POST":
            sid = "ses_new_%d" % (len(self.created) + 1)
            self.created.append(sid)
            return {"data": {"id": sid}}
        match = re.match(r"^/api/session/([^/]+)(/.*)?$", path)
        if match:
            sid, rest = match.group(1), match.group(2) or ""
            if rest == "" and method == "GET":
                return {"data": {"model": dict(self.current_model)}}
            if rest == "" and method == "DELETE":
                self.deleted.append(sid)
                return {"data": {}}
            if rest == "/model":
                model = (body or {}).get("model") or {}
                self.switches.append(dict(model))
                self.current_model = dict(model)
                return {"data": {}}
            if rest == "/interrupt":
                self.interrupts += 1
                return {"data": {}}
            if rest.startswith("/message"):
                return {"data": [dict(m) for m in self.messages.get(sid, [])]}
            if rest.startswith("/inbox"):
                return {"data": []}
            if rest == "/prompt":
                self.prompts.append(dict(body or {}))
                result = (self.prompt_results.pop(0)
                          if self.prompt_results else {"data": {"id": "msg_ok"}})
                if isinstance(result, Exception):
                    raise result
                return {"data": result}
        raise AssertionError(f"unexpected: {method} {path}")


def make_handler(oc):
    handler = object.__new__(baton.Handler)
    handler.server = SimpleNamespace(directory=tempfile.mkdtemp(prefix="baton-test-"))
    baton.oc_request = oc
    return handler


class SendIntegrityTest(unittest.TestCase):
    def setUp(self):
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        baton.PROMPT_IDS.clear()
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.PROMPT_IDS.clear)

    # --- pendingId（送信の二重防止） ---

    def test_duplicate_pendingid_returns_cached_result(self):
        oc = FakeOC()
        handler = make_handler(oc)
        body = {"text": "テスト", "sessionID": "ses_1", "pendingId": "abcd1234-send"}
        first = handler.prompt(dict(body))
        second = handler.prompt(dict(body))
        self.assertEqual(len(oc.prompts), 1)  # 二重に送っていない
        self.assertTrue(second.get("duplicate"))
        self.assertEqual(first["sessionID"], second["sessionID"])

    def test_pendingid_is_not_forwarded_to_opencode(self):
        oc = FakeOC()
        handler = make_handler(oc)
        handler.prompt({"text": "テスト", "sessionID": "ses_1", "pendingId": "abcd1234-send"})
        self.assertEqual(len(oc.prompts), 1)
        self.assertNotIn("pendingId", oc.prompts[0])

    def test_duplicate_pendingid_joins_running_send(self):
        entry, owned = baton.prompt_claim("wait1234-send")
        self.assertTrue(owned)
        oc = FakeOC()
        handler = make_handler(oc)
        out = {}

        def run():
            try:
                out["result"] = handler.prompt(
                    {"text": "テスト", "sessionID": "ses_1", "pendingId": "wait1234-send"})
            except Exception as error:  # noqa: BLE001
                out["error"] = error

        thread = threading.Thread(target=run)
        thread.start()
        time.sleep(0.2)
        baton.prompt_store("wait1234-send", entry, {"sessionID": "ses_1"})
        thread.join(timeout=10)
        self.assertNotIn("error", out)
        self.assertTrue(out["result"].get("duplicate"))
        self.assertEqual(len(oc.prompts), 0)  # 先の送信の結果をそのまま返す

    def test_failed_prompt_allows_retry_with_same_id(self):
        oc = FakeOC()
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        handler = make_handler(oc)
        body = {"text": "テスト", "sessionID": "ses_1", "pendingId": "retry1234-send"}
        with self.assertRaises(baton.RelayError):
            handler.prompt(dict(body))
        self.assertNotIn("retry1234-send", baton.PROMPT_IDS)  # 失敗は記録しない
        oc.fail_prompt_with({"data": {"id": "msg_ok"}})
        result = handler.prompt(dict(body))  # 同じ ID でも送り直す
        self.assertEqual(len(oc.prompts), 2)
        self.assertNotIn("duplicate", result)

    # --- 失敗した送信でモデルを替えたままにしない ---

    def test_retry_limited_failure_restores_model(self):
        oc = FakeOC(prompt_results=[
            baton.RelayError(LIMIT_TEXT, 429),   # 1回目: 上限
            baton.RelayError(LIMIT_TEXT, 429),   # 再送も上限
        ])
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError):
            handler.prompt({"text": "テスト", "sessionID": "ses_1"})
        # 再送で p2/m2 に替えたが、失敗したので元の go/m1 に戻っている。
        self.assertEqual(oc.current_model, {"providerID": "go", "id": "m1"})
        self.assertEqual(oc.switches,
                         [{"providerID": "p2", "id": "m2"},
                          {"providerID": "go", "id": "m1"}])
        self.assertEqual(len(oc.prompts), 2)
        self.assertEqual(len(baton.AUTO_RETURN), 0)  # 戻したので自動復帰の記録も無い

    def test_retry_blocked_failure_restores_model(self):
        oc = FakeOC(prompt_results=[
            baton.RelayError(BLOCK_TEXT, 400),   # 1回目: ブロック
            baton.RelayError(BLOCK_TEXT, 400),   # 逃がし先でもブロック
        ])
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError):
            handler.prompt({"text": "テスト", "sessionID": "ses_1"})
        self.assertEqual(oc.current_model, {"providerID": "go", "id": "m1"})
        self.assertEqual(len(oc.prompts), 2)

    def test_successful_switch_is_kept(self):
        oc = FakeOC(prompt_results=[
            baton.RelayError(LIMIT_TEXT, 429),
            {"data": {"id": "msg_ok"}},          # 再送は通る
        ])
        handler = make_handler(oc)
        result = handler.prompt({"text": "テスト", "sessionID": "ses_1"})
        self.assertEqual(oc.current_model, {"providerID": "p2", "id": "m2"})
        self.assertEqual((result.get("modelSwitched") or {}).get("to"), "p2/m2")

    # --- 割り込み送信の失敗は状態を伝える ---

    def test_steer_failure_reports_interrupted(self):
        oc = FakeOC()
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError) as ctx:
            handler.prompt({"text": "テスト", "sessionID": "ses_1", "delivery": "steer"})
        self.assertEqual(oc.interrupts, 1)
        self.assertIn("割り込みは実行済み", str(ctx.exception))
        self.assertIn("本文は届いていません", str(ctx.exception))

    def test_plain_failure_has_no_steer_note(self):
        oc = FakeOC(active=())
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError) as ctx:
            handler.prompt({"text": "テスト", "sessionID": "ses_1"})
        self.assertEqual(oc.interrupts, 0)
        self.assertNotIn("割り込みは実行済み", str(ctx.exception))

    # --- 失敗した新規セッションの抜け殻を消す ---

    def test_failed_new_session_send_removes_empty_session(self):
        oc = FakeOC(active=())
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError):
            handler.prompt({"text": "テスト", "directory": handler.server.directory,
                            "newSession": True})
        self.assertEqual(oc.created, ["ses_new_1"])
        self.assertEqual(oc.deleted, ["ses_new_1"])  # 空の抜け殻を消す

    def test_failed_new_session_send_keeps_session_with_messages(self):
        # OpenCode 側に発言が残っているときは消さない（失敗の記録が残る）。
        oc = FakeOC(active=(), messages={"ses_1": [PLAIN], "ses_new_1": [PLAIN]})
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError):
            handler.prompt({"text": "テスト", "directory": handler.server.directory,
                            "newSession": True})
        self.assertEqual(oc.created, ["ses_new_1"])
        self.assertEqual(oc.deleted, [])

    def test_failed_given_session_send_keeps_session(self):
        oc = FakeOC(messages={"ses_1": []})
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        handler = make_handler(oc)
        with self.assertRaises(baton.RelayError):
            handler.prompt({"text": "テスト", "sessionID": "ses_1"})
        self.assertEqual(oc.deleted, [])  # 既存セッションは触らない

    # --- 自動再送された発言の注記 ---

    def test_autoresend_metadata_is_exposed(self):
        oc = FakeOC()
        handler = make_handler(oc)
        message = {"type": "user", "id": "msg_u", "text": "テスト",
                   "time": {"created": int(time.time() * 1000)},
                   "metadata": {"autoResend": {"from": "go/m1", "to": "p2/m2"}}}
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": [dict(message)]}
        try:
            out = handler.list_messages({"sessionID": ["ses_1"], "limit": ["10"]})
        finally:
            baton.oc_request = orig
        users = [m for m in out["messages"] if m["role"] == "user"]
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0].get("autoResend"), {"from": "go/m1", "to": "p2/m2"})


if __name__ == "__main__":
    unittest.main()
