"""リモート MCP（POST /mcp）を実際の HTTP サーバーで検証する。

Streamable HTTP（応答は JSON）のプロトコル部分と、tools/call が baton の
処理を呼ぶ部分を確認する。OpenCode とのやり取りは FakeOC で置き換える。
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
loader = importlib.machinery.SourceFileLoader("baton_mcp_http", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_mcp_http", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False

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
baton.PROMPT_IDS_WAIT = 5.0

try:
    from test_send_integrity import FakeOC
except ImportError:  # 単体実行（python3 -m unittest tests.xxx）のとき
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_send_integrity import FakeOC


def make_server(oc, token=""):
    """baton の Handler をテスト用サーバーで起動し (base, stop) を返す。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
    server.directory = tempfile.mkdtemp(prefix="baton-mcp-http-")
    server.token = token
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


def rpc(base, payload, headers=None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + "/mcp", data=data,
                                 headers={"Content-Type": "application/json", **(headers or {})},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            raw = res.read().decode("utf-8")
            return res.status, (json.loads(raw) if raw else "")
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8")
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, {"error": raw}


def call(base, name, arguments, msg_id=10):
    return rpc(base, {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
                      "params": {"name": name, "arguments": arguments}})


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}}
INITED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


class McpHttpTest(unittest.TestCase):
    def setUp(self):
        baton.AUTO_RETURN.clear()
        baton.PROMPT_IDS.clear()

    def test_initialize_and_tools_list(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, res = rpc(base, INIT)
            self.assertEqual(code, 200)
            self.assertEqual(res["result"]["serverInfo"]["name"], "baton")
            # クライアントが要求したプロトコル版をそのまま返す
            self.assertEqual(res["result"]["protocolVersion"], "2025-06-18")
            code, res = rpc(base, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = [t["name"] for t in res["result"]["tools"]]
            self.assertEqual(len(names), 10)
            self.assertIn("baton_send", names)
            self.assertIn("baton_messages", names)
        finally:
            stop()

    def test_notification_only_returns_202(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, body = rpc(base, INITED)
            self.assertEqual(code, 202)
            self.assertEqual(body, "")
        finally:
            stop()

    def test_batch_mixed_returns_single_response(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, res = rpc(base, [INITED, {"jsonrpc": "2.0", "id": 7, "method": "ping"}])
            self.assertEqual(code, 200)
            self.assertEqual(res["id"], 7)
            self.assertEqual(res["result"], {})
        finally:
            stop()

    def test_bad_json_400(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            req = urllib.request.Request(base + "/mcp", data=b"{oops",
                                         headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=30)
            self.assertEqual(ctx.exception.code, 400)
        finally:
            stop()

    def test_get_and_delete_405(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            for method in ("GET", "DELETE"):
                req = urllib.request.Request(base + "/mcp", method=method)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=30)
                self.assertEqual(ctx.exception.code, 405)
        finally:
            stop()

    def test_unknown_tool(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, res = call(base, "nope", {}, msg_id=3)
            self.assertEqual(code, 200)
            self.assertEqual(res["error"]["code"], -32602)
        finally:
            stop()

    def test_status(self):
        oc = FakeOC()
        orig_health, orig_update = baton.opencode_health, baton.update_status
        baton.opencode_health = lambda: {"ok": True}
        baton.update_status = lambda: {"result": "idle"}
        try:
            base, stop = make_server(oc)
            try:
                code, res = call(base, "baton_status", {})
                self.assertEqual(code, 200)
                self.assertFalse(res["result"]["isError"])
                self.assertIn('"version"', res["result"]["content"][0]["text"])
            finally:
                stop()
        finally:
            baton.opencode_health, baton.update_status = orig_health, orig_update

    def test_sessions(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, res = call(base, "baton_sessions", {"limit": 20})
            self.assertEqual(code, 200)
            text = res["result"]["content"][0]["text"]
            self.assertFalse(res["result"]["isError"])
            self.assertIn("ses_1", text)
            self.assertIn("1 件", text)
        finally:
            stop()

    def test_send_and_messages(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, res = call(base, "baton_send", {"text": "テスト", "sessionID": "ses_1"}, msg_id=11)
            self.assertEqual(code, 200)
            self.assertFalse(res["result"]["isError"])
            text = res["result"]["content"][0]["text"]
            self.assertIn("送りました", text)
            self.assertIn("ses_1", text)
            self.assertEqual(len(oc.prompts), 1)
            code, res = call(base, "baton_messages", {"sessionID": "ses_1"}, msg_id=12)
            self.assertEqual(code, 200)
            text = res["result"]["content"][0]["text"]
            self.assertIn("実行中", text)
            self.assertIn("ok", text)
        finally:
            stop()

    def test_send_requires_text(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            code, res = call(base, "baton_send", {}, msg_id=13)
            self.assertEqual(code, 200)
            self.assertTrue(res["result"]["isError"])
            self.assertEqual(oc.prompts, [])
            # baton には届かない
        finally:
            stop()

    def test_bad_session_id(self):
        oc = FakeOC()
        base, stop = make_server(oc)
        try:
            for name in ("baton_messages", "baton_peek", "baton_interrupt", "baton_session_delete"):
                code, res = call(base, name, {"sessionID": "../etc"})
                self.assertTrue(res["result"]["isError"], name)
            self.assertEqual(oc.prompts, [])
            self.assertEqual(oc.deleted, [])
        finally:
            stop()

    def test_token_auth(self):
        oc = FakeOC()
        base, stop = make_server(oc, token="sekret")
        try:
            code, _ = rpc(base, INIT)
            self.assertEqual(code, 401)
            code, res = rpc(base, INIT, headers={"X-Prompt-Token": "sekret"})
            self.assertEqual(code, 200)
            code, _ = rpc(base, INIT, headers={"X-Prompt-Token": "wrong"})
            self.assertEqual(code, 401)
        finally:
            stop()

    def test_management_moved_to_mcps(self):
        oc = FakeOC()
        orig_list, orig_create = baton.list_mcp, baton.create_mcp
        baton.list_mcp = lambda: {"servers": []}
        baton.create_mcp = lambda body: {"ok": True}
        try:
            base, stop = make_server(oc)
            try:
                # 旧管理 API の相当品は /mcps に移っている
                for path in ("/mcps",):
                    req = urllib.request.Request(base + path)
                    with urllib.request.urlopen(req, timeout=30) as res:
                        self.assertEqual(res.status, 200)
                req = urllib.request.Request(base + "/mcps", data=json.dumps(
                    {"name": "x", "config": {"type": "local", "command": ["x"]}}).encode(),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=30) as res:
                    self.assertEqual(res.status, 200)
                # /mcp への旧形式の POST は JSON-RPC ではないので応答なし（202）
                code, body = rpc(base, {"name": "x", "config": {"type": "local", "command": ["x"]}})
                self.assertEqual(code, 202)
                self.assertEqual(body, "")
            finally:
                stop()
        finally:
            baton.list_mcp, baton.create_mcp = orig_list, orig_create


if __name__ == "__main__":
    unittest.main()
