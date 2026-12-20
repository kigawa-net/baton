"""MCP の OAuth サインイン中継（/mcps/{name}/auth）を検証する。

OpenCode の integration API は oc_request の差し替えで偽装する。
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
loader = importlib.machinery.SourceFileLoader("baton_mcp_auth", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_mcp_auth", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton.PROMPT_IDS.clear()
baton._limit_cache = {"at": 0.0, "limits": None}
baton.PROMPT_IDS_WAIT = 5.0


class FakeIntegrationOC:
    """integration API と /api/mcp を偽装する。"""

    def __init__(self, methods=None, attempt_status="pending",
                 has_integration=True, connect_ok=True):
        self.methods = methods if methods is not None else [
            {"id": "mcp_abc123", "type": "oauth", "label": "recl"}]
        self.attempt_status = attempt_status
        self.has_integration = has_integration
        self.connect_ok = connect_ok
        self.calls = []
        self.completed = []

    def __call__(self, method, path, body=None, timeout=120):
        self.calls.append((method, path, body))
        if path == "/api/mcp":
            items = []
            if self.has_integration:
                items.append({"name": "recl", "integrationID": "mcp_abc123",
                              "status": {"status": "needs_auth"}})
            return {"data": items}
        if path == "/api/integration/mcp_abc123" and method == "GET":
            return {"data": {"id": "mcp_abc123", "name": "recl",
                             "methods": list(self.methods)}}
        if path == "/api/integration/mcp_abc123/connect/oauth" and method == "POST":
            return {"data": {"attemptID": "con_att1", "url": "https://idp/auth",
                             "instructions": "Authorize", "mode": "auto",
                             "time": {"created": 1, "expires": 2}}}
        if path == "/api/integration/mcp_abc123/connect/oauth/con_att1" \
                and method == "GET":
            return {"data": {"status": self.attempt_status,
                             "time": {"created": 1, "expires": 2}}}
        if path == "/api/integration/mcp_abc123/connect/oauth/con_att1/complete" \
                and method == "POST":
            self.completed.append(body)
            if (body or {}).get("code") != "http://127.0.0.1:19876/callback?code=x":
                raise baton.RelayError("code が不正です", 400)
            self.attempt_status = "complete"
            return {"data": {}}
        if path == "/api/experimental/mcp/recl/connect" and method == "POST":
            if not self.connect_ok:
                raise baton.RelayError("Unauthorized", 401)
            return {"data": {}}
        raise AssertionError(f"unexpected: {method} {path}")


def make_server(oc):
    server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
    server.directory = tempfile.mkdtemp(prefix="baton-mcp-auth-")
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


def request(base, path, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    method = method or ("POST" if data else "GET")
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            raw = res.read().decode()
            return res.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, {"error": raw}


class McpAuthTest(unittest.TestCase):
    def test_start_returns_url(self):
        oc = FakeIntegrationOC()
        base, stop = make_server(oc)
        try:
            code, res = request(base, "/mcps/recl/auth", {})
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(res["attemptID"], "con_att1")
            self.assertEqual(res["url"], "https://idp/auth")
        finally:
            stop()

    def test_status_pending_then_complete(self):
        oc = FakeIntegrationOC()
        base, stop = make_server(oc)
        try:
            code, res = request(base, "/mcps/recl/auth/con_att1", method="GET")
            self.assertEqual(code, 200)
            self.assertEqual(res["status"], "pending")
            oc.attempt_status = "complete"
            code, res = request(base, "/mcps/recl/auth/con_att1", method="GET")
            self.assertEqual(res["status"], "complete")
        finally:
            stop()

    def test_complete_with_redirect_url(self):
        oc = FakeIntegrationOC()
        base, stop = make_server(oc)
        try:
            code, res = request(base, "/mcps/recl/auth/con_att1",
                                {"code": "http://127.0.0.1:19876/callback?code=x"})
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["connected"])
            self.assertEqual(len(oc.completed), 1)
        finally:
            stop()

    def test_complete_without_code_is_400(self):
        oc = FakeIntegrationOC()
        base, stop = make_server(oc)
        try:
            code, res = request(base, "/mcps/recl/auth/con_att1", {})
            self.assertEqual(code, 400)
            self.assertIn("error", res)
        finally:
            stop()

    def test_bad_attempt_id_is_400(self):
        oc = FakeIntegrationOC()
        base, stop = make_server(oc)
        try:
            code, _ = request(base, "/mcps/recl/auth/..%2fetc", method="GET")
            self.assertEqual(code, 400)
        finally:
            stop()

    def test_no_oauth_method_is_400(self):
        oc = FakeIntegrationOC(methods=[{"id": "k1", "type": "key"}])
        base, stop = make_server(oc)
        try:
            code, res = request(base, "/mcps/recl/auth", {})
            self.assertEqual(code, 400)
        finally:
            stop()

    def test_missing_integration_connects_first(self):
        # 未接続で integration が無いときは先に connect して作り直す。
        oc = FakeIntegrationOC(has_integration=False)
        state = {"connected": False}

        def oc2(method, path, body=None, timeout=120):
            if path == "/api/experimental/mcp/recl/connect" and method == "POST":
                state["connected"] = True
                return {"data": {}}
            if path == "/api/mcp":
                items = ([{"name": "recl", "integrationID": "mcp_abc123"}]
                         if state["connected"] else [])
                return {"data": items}
            return oc(method, path, body, timeout)

        base, stop = make_server(oc2)
        try:
            code, res = request(base, "/mcps/recl/auth", {})
            self.assertEqual(code, 200)
            self.assertTrue(state["connected"])
            self.assertEqual(res["attemptID"], "con_att1")
        finally:
            stop()

    def test_complete_continues_when_reconnect_fails(self):
        # 再接続に失敗しても認証は保存済みなので ok:true を返す。
        oc = FakeIntegrationOC(connect_ok=False)
        base, stop = make_server(oc)
        try:
            code, res = request(base, "/mcps/recl/auth/con_att1",
                                {"code": "http://127.0.0.1:19876/callback?code=x"})
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertFalse(res["connected"])
        finally:
            stop()


if __name__ == "__main__":
    unittest.main()
