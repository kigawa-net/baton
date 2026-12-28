"""送信フロー（/prompt）を実際の HTTP サーバーで検証する。

ハンドラ直呼びのテスト（test_send_integrity）を補い、ステータスコードと
レスポンス構造を含めて確認する。
"""
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_prompt_http", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_prompt_http", loader)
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

try:
    from test_send_integrity import FakeOC  # noqa: F401 - discover 経由の import
except ImportError:  # 単体実行（python3 -m unittest tests.xxx）のとき
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_send_integrity import FakeOC


def make_server(oc):
    """baton の Handler をテスト用サーバーで起動し (base, stop) を返す。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
    server.directory = tempfile.mkdtemp(prefix="baton-prompt-http-")
    server.token = ""
    server.require_email = ""
    server.oidc = None
    server.cors = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    orig_oc = baton.oc_request
    baton.oc_request = oc
    base = "http://127.0.0.1:%d" % server.server_address[1]

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        baton.oc_request = orig_oc

    return base, stop


def post(base, body):
    req = urllib.request.Request(
        base + "/prompt", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": raw}


class PromptHttpTest(unittest.TestCase):
    def setUp(self):
        baton.AUTO_RETURN.clear()
        baton.PROMPT_IDS.clear()

    def test_duplicate_pendingid_returns_cached_response(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            body = {"text": "テスト", "sessionID": "ses_1", "pendingId": "http-pid-0001"}
            code1, data1 = post(base, dict(body))
            code2, data2 = post(base, dict(body))
        finally:
            stop()
        self.assertEqual((code1, code2), (200, 200))
        self.assertEqual(len(oc.prompts), 1)  # 二重に送っていない
        self.assertTrue(data2.get("duplicate"))
        self.assertEqual(data1["sessionID"], data2["sessionID"])

    def test_inflight_same_pendingid_returns_409(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            entry, owned = baton.prompt_claim("http-inflight-1")
            self.assertTrue(owned)  # 別の呼び出しが送信中の状態を作る
            code, data = post(base, {"text": "テスト", "sessionID": "ses_1",
                                     "pendingId": "http-inflight-1"})
            # 完了したので、次は受理済みの結果が返る。
            baton.prompt_store("http-inflight-1", entry, {"sessionID": "ses_1"})
            code2, data2 = post(base, {"text": "テスト", "sessionID": "ses_1",
                                       "pendingId": "http-inflight-1"})
        finally:
            stop()
        self.assertEqual(code, 409)
        self.assertIn("処理中", data.get("error", ""))
        self.assertEqual(code2, 200)
        self.assertTrue(data2.get("duplicate"))
        self.assertEqual(len(oc.prompts), 0)  # 流用したので送信は0件

    def test_failed_send_allows_retry_with_same_pendingid(self):
        oc = FakeOC()
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        base, stop = make_server(oc)
        try:
            body = {"text": "テスト", "sessionID": "ses_1", "pendingId": "http-retry-01"}
            code1, data1 = post(base, dict(body))
            oc.fail_prompt_with({"data": {"id": "msg_ok"}})
            code2, data2 = post(base, dict(body))
        finally:
            stop()
        self.assertEqual(code1, 502)
        self.assertIn("error", data1)
        self.assertEqual(code2, 200)
        self.assertEqual(len(oc.prompts), 2)  # 失敗したので送り直している
        self.assertNotIn("duplicate", data2)

    def test_failed_new_session_send_removes_empty_session(self):
        oc = FakeOC(active=())
        oc.fail_prompt_with(baton.RelayError("upstream exploded", 502))
        base, stop = make_server(oc)
        try:
            code, data = post(base, {"text": "テスト", "newSession": True,
                                     "pendingId": "http-new-0001"})
        finally:
            stop()
        self.assertEqual(code, 502)
        self.assertEqual(oc.created, ["ses_new_1"])
        self.assertEqual(oc.deleted, ["ses_new_1"])  # 空の抜け殻を消す
        self.assertIn("error", data)


if __name__ == "__main__":
    unittest.main()
