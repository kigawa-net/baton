import http.server
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("mcp_baton", str(ROOT / "mcp-baton"))
spec = importlib.util.spec_from_loader("mcp_baton", loader)
mcp = importlib.util.module_from_spec(spec)
loader.exec_module(mcp)


class StubHandler(http.server.BaseHTTPRequestHandler):
    """baton の代替。登録された (method, path) に JSON を返し、受信を記録する。"""

    routes = {}
    received = []

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        StubHandler.received.append({
            "method": self.command,
            "path": self.path,
            "token": self.headers.get("X-Prompt-Token") or "",
            "body": json.loads(raw.decode("utf-8")) if raw else None,
        })
        route = (self.command, urllib.parse.urlparse(self.path).path)
        status, payload = StubHandler.routes.get(route, (200, {"ok": True}))
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = do_DELETE = _handle

    def log_message(self, *args):
        pass


def env_for(url, token=""):
    return {"BATON_URL": url, "BATON_TOKEN": token, "XDG_CONFIG_HOME": "/nonexistent-baton-test"}


class ServerBaseTest(unittest.TestCase):
    def test_default_target(self):
        env = {"BATON_URL": "", "BATON_TOKEN": "", "XDG_CONFIG_HOME": "/nonexistent-baton-test",
               "HOME": "/nonexistent-baton-test"}
        with mock.patch.dict(os.environ, env, clear=False):
            base, token, source = mcp.server_base()
            self.assertEqual(base, "http://127.0.0.1:8788")
            self.assertEqual(token, "")
            self.assertEqual(source, "baton.json")

    def test_config_file(self):
        with tempfile.TemporaryDirectory() as td:
            cfgdir = pathlib.Path(td) / "baton"
            cfgdir.mkdir()
            (cfgdir / "baton.json").write_text(
                json.dumps({"host": "192.168.1.10", "port": 9000, "token": "cfg-tok"}), encoding="utf-8")
            env = {"BATON_URL": "", "BATON_TOKEN": "", "XDG_CONFIG_HOME": td}
            with mock.patch.dict(os.environ, env, clear=False):
                base, token, _ = mcp.server_base()
                self.assertEqual(base, "http://192.168.1.10:9000")
                self.assertEqual(token, "cfg-tok")
                # 環境変数のトークンが優先
                os.environ["BATON_TOKEN"] = "env-tok"
                try:
                    _, token, _ = mcp.server_base()
                    self.assertEqual(token, "env-tok")
                finally:
                    del os.environ["BATON_TOKEN"]

    def test_ipv6_host(self):
        with tempfile.TemporaryDirectory() as td:
            cfgdir = pathlib.Path(td) / "baton"
            cfgdir.mkdir()
            (cfgdir / "baton.json").write_text(json.dumps({"host": "::1"}), encoding="utf-8")
            env = {"BATON_URL": "", "BATON_TOKEN": "", "XDG_CONFIG_HOME": td}
            with mock.patch.dict(os.environ, env, clear=False):
                base, _, _ = mcp.server_base()
                self.assertEqual(base, "http://[::1]:8788")

    def test_broken_config_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            cfgdir = pathlib.Path(td) / "baton"
            cfgdir.mkdir()
            (cfgdir / "baton.json").write_text("{oops", encoding="utf-8")
            env = {"BATON_URL": "", "BATON_TOKEN": "", "XDG_CONFIG_HOME": td}
            with mock.patch.dict(os.environ, env, clear=False):
                base, _, _ = mcp.server_base()
                self.assertEqual(base, "http://127.0.0.1:8788")


class ProtocolTest(unittest.TestCase):
    def test_initialize_and_list(self):
        init = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "baton")
        listing = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = [t["name"] for t in listing["result"]["tools"]]
        self.assertIn("baton_send", names)
        self.assertIn("baton_messages", names)
        self.assertEqual(len(names), len(set(names)))

    def test_unknown_tool_and_notification(self):
        err = mcp.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                  "params": {"name": "nope", "arguments": {}}})
        self.assertEqual(err["error"]["code"], -32602)
        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        # 未知メソッドは応答を求められているときだけエラーを返す
        err = mcp.handle_request({"jsonrpc": "2.0", "id": 9, "method": "resources/list"})
        self.assertEqual(err["error"]["code"], -32601)
        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "method": "resources/list"}))


class WithStub(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        StubHandler.routes = {}
        StubHandler.received = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def patch(self, token=""):
        env = env_for(f"http://127.0.0.1:{self.port}", token)
        return mock.patch.dict(os.environ, env, clear=False)


class ToolHttpTest(WithStub):
    def test_status_sends_token(self):
        StubHandler.routes = {("GET", "/health"): (200, {"ok": True, "version": "9.9.9"})}
        with self.patch(token="sekret"):
            out = mcp.do_status({})
        self.assertFalse(out["isError"])
        self.assertIn("9.9.9", out["content"][0]["text"])
        req = StubHandler.received[0]
        self.assertEqual(req["method"], "GET")
        self.assertEqual(req["token"], "sekret")

    def test_sessions_format(self):
        StubHandler.routes = {("GET", "/sessions"): (200, {"sessions": [
            {"id": "ses_a", "title": "レビュー", "directory": "/home/kigawa/dev/x",
             "updated": 1760000000000, "active": True},
            {"id": "ses_b", "title": "", "directory": None, "updated": 0, "offline": True},
        ]})}
        with self.patch():
            out = mcp.do_sessions({"limit": 20, "directory": "/home/kigawa/dev/x"})
        self.assertFalse(out["isError"])
        text = out["content"][0]["text"]
        self.assertIn("2 件", text)
        self.assertIn("▶ ses_a  レビュー", text)
        self.assertIn("⏸ ses_b", text)
        req = StubHandler.received[0]
        self.assertIn("directory=%2Fhome%2Fkigawa%2Fdev%2Fx", req["path"])

    def test_sessions_limit_range(self):
        with self.patch():
            self.assertTrue(mcp.do_sessions({"limit": 99})["isError"])
            self.assertTrue(mcp.do_sessions({"limit": "abc"})["isError"])
            self.assertTrue(mcp.do_sessions({"archived": "maybe"})["isError"])

    def test_send_prompt(self):
        StubHandler.routes = {("POST", "/prompt"): (200, {
            "sessionID": "ses_x", "how": "steer", "steered": True, "expanded": True,
            "itemID": "msg_1", "files": 2, "modelSwitched": None, "duplicate": False})}
        with self.patch():
            out = mcp.do_send({"text": "/review この辺を", "sessionID": "ses_x",
                               "delivery": "steer", "files": ["/tmp/a.png"]})
        self.assertFalse(out["isError"])
        text = out["content"][0]["text"]
        self.assertIn("ses_x", text)
        self.assertIn("割り込み", text)
        self.assertIn("ショートカット", text)
        req = StubHandler.received[0]
        self.assertEqual(req["body"]["text"], "/review この辺を")
        self.assertEqual(req["body"]["delivery"], "steer")
        self.assertNotIn("newSession", req["body"])

    def test_send_validation(self):
        with self.patch():
            self.assertTrue(mcp.do_send({})["isError"])
            self.assertTrue(mcp.do_send({"text": "  "})["isError"])
            self.assertTrue(mcp.do_send({"text": "x", "delivery": "now"})["isError"])
            self.assertTrue(mcp.do_send({"text": "x", "files": "not-a-list"})["isError"])
            # baton には届かない
            self.assertEqual(StubHandler.received, [])

    def test_send_duplicate_marked(self):
        StubHandler.routes = {("POST", "/prompt"): (200, {
            "sessionID": "ses_x", "duplicate": True, "how": "queued", "steered": False,
            "expanded": False, "files": 0, "modelSwitched": None})}
        with self.patch():
            out = mcp.do_send({"text": "もう一回", "pendingId": "abcd1234"})
        self.assertIn("二重には送っていません", out["content"][0]["text"])

    def test_messages_format(self):
        StubHandler.routes = {("GET", "/messages"): (200, {
            "sessionID": "ses_x", "running": True, "inbox": 1,
            "messages": [
                {"role": "user", "text": "直して", "time": 1760000000000},
                {"role": "assistant", "text": "はい" * 3000, "time": 1760000001000},
            ]})}
        with self.patch():
            out = mcp.do_messages({"sessionID": "ses_x", "limit": 10})
        self.assertFalse(out["isError"])
        text = out["content"][0]["text"]
        self.assertIn("実行中: はい", text)
        self.assertIn("[user", text)
        self.assertIn("[assistant", text)
        self.assertIn("残り", text)  # 長い発言は丸める

    def test_messages_empty(self):
        StubHandler.routes = {("GET", "/messages"): (200, {"sessionID": "ses_x", "messages": []})}
        with self.patch():
            out = mcp.do_messages({"sessionID": "ses_x"})
        self.assertFalse(out["isError"])
        self.assertIn("会話はまだありません", out["content"][0]["text"])

    def test_bad_session_id(self):
        with self.patch():
            for tool in (mcp.do_messages, mcp.do_peek, mcp.do_interrupt):
                self.assertTrue(tool({"sessionID": "../etc"})["isError"])
            self.assertTrue(mcp.do_session_update({"sessionID": "ses_x; rm"})["isError"])
            self.assertTrue(mcp.do_session_delete({"sessionID": ""})["isError"])
            self.assertEqual(StubHandler.received, [])

    def test_update_and_delete_paths(self):
        StubHandler.routes = {
            ("PATCH", "/sessions/ses_ok"): (200, {"ok": True}),
            ("DELETE", "/sessions/ses_ok"): (200, {"ok": True}),
        }
        with self.patch():
            out = mcp.do_session_update({"sessionID": "ses_ok", "archived": True})
            self.assertFalse(out["isError"])
            out = mcp.do_session_delete({"sessionID": "ses_ok"})
            self.assertFalse(out["isError"])
        self.assertEqual(StubHandler.received[0]["body"], {"archived": True})
        self.assertEqual(StubHandler.received[1]["method"], "DELETE")

    def test_update_requires_fields(self):
        with self.patch():
            self.assertTrue(mcp.do_session_update({"sessionID": "ses_ok"})["isError"])
            self.assertEqual(StubHandler.received, [])

    def test_shortcuts_list(self):
        StubHandler.routes = {("GET", "/shortcuts"): (200, {"shortcuts": [
            {"name": "review", "text": "レビューして"},
            {"name": "daily", "text": "日報をまとめて"},
        ]})}
        with self.patch():
            out = mcp.do_shortcuts({})
        self.assertIn("review: レビューして", out["content"][0]["text"])

    def test_connection_refused(self):
        # 何も待ち受けていないポート。エラーを isError で返し、案内を含める。
        env = env_for("http://127.0.0.1:1", "")
        with mock.patch.dict(os.environ, env, clear=False):
            out = mcp.do_status({})
        self.assertTrue(out["isError"])
        self.assertIn("接続できません", out["content"][0]["text"])

    def test_http_error_keeps_detail(self):
        StubHandler.routes = {("GET", "/health"): (401, {"error": "token"})}
        with self.patch():
            out = mcp.do_status({})
        self.assertTrue(out["isError"])
        self.assertIn("401", out["content"][0]["text"])


class SendFormatTest(unittest.TestCase):
    def test_queued_result(self):
        data = {"queued": {"id": "p1", "text": "保留された本文"}}
        # do_send の queued 分岐だけを見るため、_request を差し替える
        with mock.patch.object(mcp, "_request", return_value=data):
            out = mcp.do_send({"text": "hello"})
        self.assertIn("送信待ちに積みました", out["content"][0]["text"])
        self.assertIn("p1", out["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
