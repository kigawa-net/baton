"""anthropic-gateway（OIDC の Workload Identity Federation で中継する）を検証する。

- 設定の読み方と JWT の読解
- トークン交換のリクエスト形式（grant_type / assertion / federation_rule_id /
  organization_id。audience は送らない）とエラーの伝え方
- アクセストークンのメモリ保持と期限前の自動更新
- 中継: 認証ヘッダーの差し込み・SSE のそのまま流し・利用量の記録・失敗の応答
"""
import http.client
import importlib.machinery
import importlib.util
import json
import base64
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "anthropic_gateway", str(ROOT / "anthropic-gateway"))
gateway = importlib.util.module_from_spec(
    importlib.util.spec_from_loader("anthropic_gateway", loader))
loader.exec_module(gateway)


def make_jwt(exp=None, sub="system:serviceaccount:baton:gateway",
             aud="https://api.anthropic.com"):
    """検証はしない JWT（中身だけ読むのでこの形で十分）。"""
    exp = int(time.time()) + 3600 if exp is None else int(exp)
    payload = {"sub": sub, "aud": aud, "exp": exp,
               "iss": "https://kubernetes.default.svc.cluster.local"}

    def b64(raw):
        return base64.urlsafe_b64encode(
            json.dumps(raw).encode()).decode().rstrip("=")

    return f"{b64({'alg': 'RS256', 'typ': 'JWT'})}.{b64(payload)}.signature"


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        config = gateway.load_config(env={})
        self.assertEqual("https://api.anthropic.com",
                         config["anthropicBaseURL"])
        self.assertEqual(8790, config["listenPort"])

    def test_json_file_and_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gateway.json"
            path.write_text(json.dumps({
                "listenPort": 9000, "federationRuleId": "fdrl_file"}),
                encoding="utf-8")
            config = gateway.load_config(str(path), env={
                "ANTHROPIC_GATEWAY_LISTEN_PORT": "9100",
                "ANTHROPIC_GATEWAY_ORGANIZATION_ID": "org-x"})
            self.assertEqual(9100, config["listenPort"])   # 環境変数が勝つ
            self.assertEqual("fdrl_file", config["federationRuleId"])
            self.assertEqual("org-x", config["organizationId"])

    def test_bad_values_are_reported(self):
        with self.assertRaises(gateway.GatewayError):
            gateway.load_config(env={"ANTHROPIC_GATEWAY_LISTEN_PORT": "x"})


class JwtTest(unittest.TestCase):
    def test_claims_and_expiry(self):
        token = make_jwt(exp=1700000000, sub="system:serviceaccount:a:b")
        self.assertEqual(1700000000, gateway.jwt_expires_at(token))
        self.assertEqual("system:serviceaccount:a:b",
                         gateway.jwt_claims(token)["sub"])
        self.assertEqual("https://api.anthropic.com",
                         gateway.jwt_claims(token)["aud"])

    def test_broken_token_has_no_expiry(self):
        self.assertEqual({}, gateway.jwt_claims("not-a-jwt"))
        self.assertIsNone(gateway.jwt_expires_at("not-a-jwt"))


class TokenSourceTest(unittest.TestCase):
    def test_missing_file_reports_503(self):
        source = gateway.TokenSource({"tokenFile": "/nonexistent/token"})
        with self.assertRaises(gateway.GatewayError) as caught:
            source.read()
        self.assertEqual(503, caught.exception.status)

    def test_primary_then_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            primary = Path(tmp) / "primary"
            fallback = Path(tmp) / "fallback"
            fallback.write_text(make_jwt(sub="fb"), encoding="utf-8")
            source = gateway.TokenSource({"tokenFile": str(primary),
                                          "tokenFileFallback": str(fallback)})
            token, path = source.read()
            self.assertEqual(fallback, path)
            self.assertIn("fb", gateway.jwt_claims(token)["sub"])
            primary.write_text(make_jwt(sub="pr"), encoding="utf-8")
            token, path = source.read()
            self.assertEqual(primary, path)

    def test_status_includes_audience(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "token"
            path.write_text(make_jwt(aud="https://api.anthropic.com"),
                            encoding="utf-8")
            source = gateway.TokenSource({"tokenFile": str(path),
                                          "tokenFileFallback": ""})
            status = source.status()
            self.assertTrue(status["ok"])
            self.assertEqual(["https://api.anthropic.com"], status["audience"])
            self.assertGreater(status["secondsLeft"], 0)


class FakeResponse:
    """urlopen の戻り値の見せかけ（読み取りだけ）。"""

    def __init__(self, body, status=200):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class OAuthClientTest(unittest.TestCase):
    def _client(self, respond, config_extra=None):
        seen = {}

        def opener(request, timeout=None):
            seen["url"] = request.full_url
            seen["body"] = request.data.decode("utf-8")
            seen["headers"] = dict(request.headers)
            result = respond(request)
            if isinstance(result, Exception):
                raise result
            return result

        config = dict(gateway.DEFAULT_CONFIG)
        config.update({"federationRuleId": "fdrl_abc123",
                       "organizationId": "11111111-2222-3333-4444-555555555555",
                       "tokenExchangeScope": "inference"})
        config.update(config_extra or {})
        return gateway.OAuthClient(config, opener=opener), seen

    def test_request_shape(self):
        def respond(request):
            return FakeResponse(json.dumps(
                {"access_token": "access-1", "expires_in": 600}).encode())

        client, seen = self._client(respond)
        token, expires_at = client.exchange(make_jwt())
        self.assertEqual("access-1", token)
        self.assertEqual("https://api.anthropic.com/v1/oauth/token",
                         seen["url"])
        fields = urllib.parse.parse_qs(seen["body"])
        self.assertEqual(["urn:ietf:params:oauth:grant-type:jwt-bearer"],
                         fields["grant_type"])
        self.assertTrue(fields["assertion"][0].count(".") == 2)
        self.assertEqual(["fdrl_abc123"], fields["federation_rule_id"])
        self.assertEqual(
            ["11111111-2222-3333-4444-555555555555"], fields["organization_id"])
        self.assertEqual(["inference"], fields["scope"])
        # audience は送らない（Anthropic 側が受け付けない）
        self.assertNotIn("audience", fields)
        self.assertGreater(expires_at, time.time() + 500)

    def test_missing_ids_fail_before_calling(self):
        client, seen = self._client(
            lambda request: None, config_extra={"federationRuleId": "",
                                                "organizationId": ""})
        with self.assertRaises(gateway.GatewayError) as caught:
            client.exchange(make_jwt())
        self.assertEqual(503, caught.exception.status)
        self.assertIn("federationRuleId", str(caught.exception))
        self.assertEqual({}, seen, "設定不足なら何も送らない")

    def test_http_error_is_wrapped(self):
        def respond(request):
            raise urllib.error.HTTPError(
                request.full_url, 400, "bad",
                {}, io_bytes(b'{"error":{"message":"bad grant"}}'))

        client, _seen = self._client(respond)
        with self.assertRaises(gateway.GatewayError) as caught:
            client.exchange(make_jwt())
        self.assertEqual(502, caught.exception.status)
        self.assertIn("bad grant", str(caught.exception))

    def test_missing_token_and_bad_json(self):
        client, _seen = self._client(
            lambda request: FakeResponse(b'{"expires_in": 600}'))
        with self.assertRaises(gateway.GatewayError):
            client.exchange(make_jwt())

        client, _seen = self._client(lambda request: FakeResponse(b"not json"))
        with self.assertRaises(gateway.GatewayError):
            client.exchange(make_jwt())

    def test_default_expiry_is_600(self):
        client, _seen = self._client(
            lambda request: FakeResponse(b'{"access_token": "a"}'))
        _token, expires_at = client.exchange(make_jwt())
        self.assertAlmostEqual(600, expires_at - time.time(), delta=5)


def io_bytes(raw):
    import io
    return io.BytesIO(raw)


class TokenManagerTest(unittest.TestCase):
    def _manager(self, expires_in=600, now=None, fail=False):
        calls = {"n": 0}
        clock = {"t": 1000.0}
        source = gateway.TokenSource({"tokenFile": "", "tokenFileFallback": ""})
        source.read = lambda: (make_jwt(exp=int(clock["t"]) + 3600), "fake")

        def exchange(jwt):
            calls["n"] += 1
            if fail:
                raise gateway.GatewayError("交換に失敗", 502)
            return "access", clock["t"] + expires_in

        oauth = gateway.OAuthClient(gateway.DEFAULT_CONFIG)
        oauth.exchange = exchange
        manager = gateway.TokenManager(
            {"refreshMargin": 60}, source=source, oauth=oauth,
            now=lambda: clock["t"])
        return manager, calls, clock

    def test_token_is_cached_until_margin(self):
        manager, calls, clock = self._manager(expires_in=600)
        self.assertEqual("access", manager.token())
        self.assertEqual(1, calls["n"])
        clock["t"] += 300   # 残り 300 秒（まだ余裕）
        self.assertEqual("access", manager.token())
        self.assertEqual(1, calls["n"], "期限前に張り替えない")
        clock["t"] += 250   # 残り 50 秒（マージン 60 秒以内）
        self.assertEqual("access", manager.token())
        self.assertEqual(2, calls["n"], "期限前に自動で張り替える")

    def test_failure_is_reported_and_kept(self):
        manager, _calls, _clock = self._manager(fail=True)
        with self.assertRaises(gateway.GatewayError):
            manager.token()
        self.assertIn("交換に失敗", manager.status()["lastError"])
        self.assertFalse(manager.status()["ok"])

    def test_zero_lifetime_token_is_rejected(self):
        manager, _calls, _clock = self._manager(expires_in=0)
        with self.assertRaises(gateway.GatewayError):
            manager.token()


class UsageTest(unittest.TestCase):
    def test_sniffer_reads_sse_usage(self):
        usage = gateway.UsageLog(keep=10)
        sniffer = gateway.UsageSniffer(usage, model_hint=None)
        sniffer.feed(b'event: message_start\ndata: {"type":"message_start",'
                     b'"message":{"model":"claude-x","usage":'
                     b'{"input_tokens":11}}}\n\n')
        sniffer.feed(b'data: {"type":"message_delta","usage":'
                     b'{"output_tokens":7}}\n\n')
        sniffer.feed(b"data: keep-alive\n\n")
        sniffer.finish()
        snapshot = usage.snapshot()
        # 入力と出力は1リクエスト1件にまとまる
        self.assertEqual(1, snapshot["total"]["requests"])
        self.assertEqual(11, snapshot["total"]["inputTokens"])
        self.assertEqual(7, snapshot["total"]["outputTokens"])
        self.assertEqual("claude-x", snapshot["usage"][0]["model"])

    def test_sniffer_reads_plain_json_body(self):
        usage = gateway.UsageLog(keep=10)
        sniffer = gateway.UsageSniffer(usage, model_hint="hint-model")
        sniffer.feed(json.dumps({
            "id": "msg_1", "model": "claude-y",
            "usage": {"input_tokens": 3, "output_tokens": 5}}).encode())
        sniffer.finish()
        snapshot = usage.snapshot()
        self.assertEqual(1, snapshot["total"]["requests"])
        self.assertEqual(3, snapshot["total"]["inputTokens"])
        self.assertEqual("claude-y", snapshot["usage"][0]["model"])

    def test_log_is_capped(self):
        usage = gateway.UsageLog(keep=3)
        for i in range(10):
            usage.record({"at": i, "inputTokens": 1, "outputTokens": 0})
        snapshot = usage.snapshot()
        self.assertEqual(3, len(snapshot["usage"]))
        self.assertEqual(3, snapshot["total"]["requests"])


class ProxyTest(unittest.TestCase):
    """フェイクの OAuth・Anthropic に向けて中継を一通り確かめる。"""

    def setUp(self):
        self.oauth_calls = []
        self.upstream_calls = []

        # --- OAuth のフェイク
        oauth = self

        class OAuthHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8")
                oauth.oauth_calls.append(
                    urllib.parse.parse_qs(body))
                payload = json.dumps(
                    {"access_token": "access-token-1",
                     "expires_in": 600}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        self.oauth_server = ThreadingHTTPServer(("127.0.0.1", 0), OAuthHandler)
        threading.Thread(target=self.oauth_server.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.oauth_server.server_close)
        self.addCleanup(self.oauth_server.shutdown)

        # --- Anthropic のフェイク
        upstream = self

        class UpstreamHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                upstream.upstream_calls.append({
                    "path": self.path,
                    "headers": {k.lower(): v
                                for k, v in self.headers.items()},
                    "body": body,
                })
                if self.path.startswith("/v1/messages/stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(
                        b'data: {"type":"message_start","message":'
                        b'{"model":"claude-test","usage":'
                        b'{"input_tokens":5}}}\n\n')
                    self.wfile.flush()
                    self.wfile.write(
                        b'data: {"type":"message_delta","usage":'
                        b'{"output_tokens":9}}\n\n')
                    return
                payload = json.dumps({
                    "id": "msg_1", "model": "claude-test",
                    "usage": {"input_tokens": 5, "output_tokens": 9},
                    "content": [{"type": "text", "text": "はい"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        self.upstream_server = ThreadingHTTPServer(
            ("127.0.0.1", 0), UpstreamHandler)
        threading.Thread(target=self.upstream_server.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.upstream_server.server_close)
        self.addCleanup(self.upstream_server.shutdown)

        # --- トークンファイル
        self.tmp = tempfile.TemporaryDirectory(prefix="anthropic-gateway-")
        self.addCleanup(self.tmp.cleanup)
        token_path = Path(self.tmp.name) / "sa-token"
        token_path.write_text(make_jwt(), encoding="utf-8")

        config = dict(gateway.DEFAULT_CONFIG)
        config.update({
            "listenHost": "127.0.0.1",
            "listenPort": 0,
            "anthropicBaseURL": "http://127.0.0.1:%d"
                                % self.upstream_server.server_address[1],
            "oauthURL": "http://127.0.0.1:%d"
                        % self.oauth_server.server_address[1],
            "federationRuleId": "fdrl_test",
            "organizationId": "11111111-2222-3333-4444-555555555555",
            "tokenFile": str(token_path),
            "tokenFileFallback": "",
            "listenToken": "",
        })
        self.server = gateway.make_server(config)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def call(self, method, path, body=None, headers=None):
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    def test_messages_are_proxied_with_injected_auth(self):
        status, headers, raw = self.call(
            "POST", "/v1/messages",
            {"model": "claude-test", "max_tokens": 10,
             "messages": [{"role": "user", "content": "やあ"}]},
            headers={"Content-Type": "application/json",
                     "X-Api-Key": "pod-fake-key",
                     "Authorization": "Bearer pod-fake-token"})
        self.assertEqual(200, status, raw)
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual("はい", payload["content"][0]["text"])
        self.assertEqual("anthropic", headers.get("X-Gateway"))

        upstream = self.upstream_calls[0]
        self.assertEqual("/v1/messages", upstream["path"])
        # Pod が持ち込んだ認証は消し、Gateway の短命トークンを足す
        self.assertEqual("Bearer access-token-1",
                         upstream["headers"]["authorization"])
        self.assertNotIn("x-api-key", upstream["headers"])
        # 交換は1回だけ（2回目の要求で再交換しない）
        self.assertEqual(1, len(self.oauth_calls))
        self.assertEqual(["fdrl_test"],
                         self.oauth_calls[0]["federation_rule_id"])

        status, _headers, raw = self.call(
            "POST", "/v1/messages", {"model": "claude-test"})
        self.assertEqual(200, status, raw)
        self.assertEqual(1, len(self.oauth_calls), "トークンは使い回す")
        self.assertEqual(2, len(self.upstream_calls))

    def test_streaming_response_is_relayed_and_counted(self):
        status, headers, raw = self.call(
            "POST", "/v1/messages/stream", {"model": "claude-test"})
        self.assertEqual(200, status, raw)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        self.assertIn(b"message_start", raw)
        self.assertIn(b"message_delta", raw)
        usage = self.server.usage.snapshot()
        self.assertEqual(1, usage["total"]["requests"])
        self.assertEqual(5, usage["total"]["inputTokens"])
        self.assertEqual(9, usage["total"]["outputTokens"])
        self.assertEqual("claude-test", usage["usage"][0]["model"])

    def test_health_and_usage(self):
        status, _headers, raw = self.call("GET", "/health")
        self.assertEqual(200, status)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["tokenSource"]["ok"])
        self.assertIn("127.0.0.1", payload["baseURL"])
        # まだ中継していないのでアクセストークンは未交換
        self.assertFalse(payload["accessToken"]["ok"])
        self.call("POST", "/v1/messages", {"model": "claude-test"})
        status, _headers, raw = self.call("GET", "/health")
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["accessToken"]["ok"],
                        "中継するとアクセストークンが保持される")
        self.assertGreater(payload["accessToken"]["secondsLeft"], 0)

        status, _headers, raw = self.call("GET", "/usage")
        self.assertEqual(200, status)
        snapshot = json.loads(raw.decode("utf-8"))
        self.assertEqual(1, snapshot["total"]["requests"],
                         "中継した分が利用量に残る")
        self.assertEqual(5, snapshot["total"]["inputTokens"])

    def test_listen_token_is_enforced(self):
        # /health は稼働確認用に開いたまま
        status, _headers, _raw = self.call("GET", "/health")
        self.assertEqual(200, status)
        # 中継と利用量は認証を通す
        self.server.config["listenToken"] = "shared-secret"
        status, _headers, _raw = self.call("POST", "/v1/messages", {})
        self.assertEqual(401, status)
        status, _headers, _raw = self.call("GET", "/usage")
        self.assertEqual(401, status)
        status, _headers, _raw = self.call(
            "GET", "/usage", headers={"X-Gateway-Token": "shared-secret"})
        self.assertEqual(200, status)

    def test_upstream_failure_is_502(self):
        self.server.config["anthropicBaseURL"] = "http://127.0.0.1:1"
        status, _headers, raw = self.call("POST", "/v1/messages", {})
        self.assertEqual(502, status)
        self.assertIn("error", json.loads(raw.decode("utf-8")))

    def test_missing_rule_id_is_503(self):
        """設定不足は交換前に、分かりやすい 503 で返す。"""
        self.server.config["federationRuleId"] = ""
        status, _headers, raw = self.call("POST", "/v1/messages", {})
        self.assertEqual(503, status)
        self.assertIn("federationRuleId",
                      json.loads(raw.decode("utf-8"))["error"])
        self.assertEqual([], self.upstream_calls, "上流には行かない")


if __name__ == "__main__":
    unittest.main()
