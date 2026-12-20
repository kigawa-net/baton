"""anthropic-gateway の利用量取り込み（トークン統合）を検証する。

- gateway の /usage エントリを baton 側で永続集計する（requestID で重複排除、
  日別・モデル別に畳む。gateway 側はリング500件のメモリだけなので）
- gateway_usage_tick: URL 未設定なら触らない／成功で lastPoll／失敗で lastError
- GET /usage に tokens が載ること、リセットで消えること
- 設定キー（anthropic_gateway_url / token）のバリデーション
"""
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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


def entry(at, request_id=None, model="claude-sonnet", input_tokens=10,
          output_tokens=5):
    return {"at": at, "requestID": request_id, "model": model,
            "inputTokens": input_tokens, "outputTokens": output_tokens}


class FakeGateway:
    """anthropic-gateway の /usage だけを再現する。"""

    def __init__(self, token=""):
        self.payload = {"usage": [], "total": {"requests": 0}}
        self.status = 200
        self.token = token
        self.auths = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.auths.append(self.headers.get("Authorization") or "")
                if outer.token and ((self.headers.get("Authorization") or "")
                                    != "Bearer " + outer.token):
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(b'{"error": "unauthorized"}')
                    return
                body = json.dumps(outer.payload).encode("utf-8")
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class UsageStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_file = baton.TOKEN_USAGE_FILE
        baton.TOKEN_USAGE_FILE = Path(self.tmp.name) / "token-usage.json"

    def tearDown(self):
        baton.TOKEN_USAGE_FILE = self.orig_file
        self.tmp.cleanup()

    def test_merge_dedups_by_request_id(self):
        # 同じエントリが連続ポーリングに二度現れる（リングの重複）。
        data, added = baton.token_usage_merge([
            entry(1796000000000, "msg_1"),
            entry(1796000000000, "msg_1"),
            entry(1796000001000, "msg_2"),
        ])
        self.assertEqual(added, 2)
        self.assertEqual(sum(v["requests"] for v in data["days"].values()), 2)
        self.assertEqual(sum(v["inputTokens"] for v in data["days"].values()), 20)

    def test_merge_aggregates_by_day_and_model(self):
        data, added = baton.token_usage_merge([
            entry(1796000000000, "msg_1", model="claude-sonnet",
                  input_tokens=10, output_tokens=5),
            entry(1796086400000, "msg_2", model="claude-opus",
                  input_tokens=100, output_tokens=50),
        ])
        self.assertEqual(added, 2)
        self.assertEqual(len(data["days"]), 2)
        self.assertEqual(data["models"]["claude-sonnet"],
                         {"requests": 1, "inputTokens": 10, "outputTokens": 5})
        self.assertEqual(data["models"]["claude-opus"],
                         {"requests": 1, "inputTokens": 100, "outputTokens": 50})

    def test_merge_skips_idless_old_entries(self):
        # 目印の無い行は「最終取得より新しい時刻」だけ。二度取得しても増えない。
        data, added = baton.token_usage_merge([entry(1796000000000, None)])
        self.assertEqual(added, 1)
        data, added = baton.token_usage_merge([entry(1796000000000, None)], data)
        self.assertEqual(added, 0)
        # 新しい時刻なら数える。
        data, added = baton.token_usage_merge([entry(1796000001000, None)], data)
        self.assertEqual(added, 1)

    def test_merge_rejects_bad_rows(self):
        data, added = baton.token_usage_merge([
            "not-a-dict", {"at": "bad"}, {"at": -1}, {},  # at 無し
            {"at": 1796000000000, "requestID": "m",
             "inputTokens": "x", "outputTokens": None},  # 数値化できない
            {"at": 1796000000000, "requestID": "z",
             "inputTokens": 0, "outputTokens": 0},        # 両方0は数えない
            {"at": 1796000001000, "requestID": "m2",
             "inputTokens": -5, "outputTokens": 7},        # 負は0に詰める
        ])
        self.assertEqual(added, 1)
        self.assertEqual(data["days"][sorted(data["days"])[0]]["inputTokens"], 0)
        self.assertEqual(data["days"][sorted(data["days"])[0]]["outputTokens"], 7)

    def test_seen_is_capped(self):
        entries = [entry(1796000000000 + i, f"msg_{i}")
                   for i in range(baton.TOKEN_USAGE_SEEN_MAX + 10)]
        data, added = baton.token_usage_merge(entries)
        self.assertEqual(len(data["seen"]), baton.TOKEN_USAGE_SEEN_MAX)
        # 切っても合計は保たれる（目印だけが減る）。
        self.assertEqual(sum(v["requests"] for v in data["days"].values()),
                         baton.TOKEN_USAGE_SEEN_MAX + 10)

    def test_stats_shape(self):
        data, _added = baton.token_usage_merge([entry(1796000000000, "msg_1")])
        baton.save_token_usage(data)
        stats = baton.token_usage_stats()
        self.assertEqual(stats["total"]["requests"], 1)
        self.assertEqual(stats["total"]["inputTokens"], 10)
        self.assertEqual(stats["total"]["outputTokens"], 5)
        self.assertEqual(len(stats["byDay"]), 1)
        self.assertEqual(stats["byModel"][0][0], "claude-sonnet")
        self.assertIsNone(stats["lastPoll"])
        self.assertIsNone(stats["lastError"])

    def test_broken_file(self):
        baton.TOKEN_USAGE_FILE.write_text("{bad", encoding="utf-8")
        self.assertEqual(baton.token_usage_stats()["total"]["requests"], 0)
        baton.TOKEN_USAGE_FILE.write_text('["not", "a", "dict"]', encoding="utf-8")
        self.assertEqual(baton.token_usage_stats()["total"]["requests"], 0)


class GatewayTickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_file = baton.TOKEN_USAGE_FILE
        self.orig_load_config = baton.load_config
        baton.TOKEN_USAGE_FILE = Path(self.tmp.name) / "token-usage.json"
        self.gateway = None
        self.config = {}

        def fake_load_config():
            return dict(self.config)

        baton.load_config = fake_load_config

    def tearDown(self):
        baton.TOKEN_USAGE_FILE = self.orig_file
        baton.load_config = self.orig_load_config
        if self.gateway is not None:
            self.gateway.close()
        self.tmp.cleanup()

    def test_unconfigured_does_not_fetch(self):
        self.gateway = FakeGateway()
        self.config = {}
        self.assertIsNone(baton.gateway_usage_tick())
        self.assertEqual(self.gateway.auths, [])
        self.assertFalse(baton.TOKEN_USAGE_FILE.exists())

    def test_success_records_poll(self):
        self.gateway = FakeGateway()
        self.gateway.payload = {
            "usage": [entry(1796000000000, "msg_1")],
            "total": {"requests": 1, "inputTokens": 10, "outputTokens": 5},
        }
        self.config = {"anthropic_gateway_url": self.gateway.url + "/"}
        self.assertTrue(baton.gateway_usage_tick())
        stats = baton.token_usage_stats()
        self.assertEqual(stats["total"]["requests"], 1)
        self.assertIsInstance(stats["lastPoll"], int)
        self.assertIsNone(stats["lastError"])

    def test_sends_listen_token(self):
        self.gateway = FakeGateway(token="sekret")
        self.gateway.payload = {"usage": [], "total": {}}
        self.config = {"anthropic_gateway_url": self.gateway.url,
                       "anthropic_gateway_token": "sekret"}
        self.assertTrue(baton.gateway_usage_tick())
        self.assertEqual(self.gateway.auths, ["Bearer sekret"])
        # トークンが違うと失敗して lastError に残る。
        self.config["anthropic_gateway_token"] = "wrong"
        self.assertFalse(baton.gateway_usage_tick())
        self.assertIn("401", baton.token_usage_stats()["lastError"] or "")

    def test_failure_records_error(self):
        self.gateway = FakeGateway()
        self.gateway.status = 500
        self.config = {"anthropic_gateway_url": self.gateway.url}
        self.assertFalse(baton.gateway_usage_tick())
        self.assertTrue(baton.token_usage_stats()["lastError"])

    def test_error_does_not_grow_file(self):
        # 同じ失敗を書き直さない（巡回がファイルを増やさない）。
        self.config = {"anthropic_gateway_url": "http://127.0.0.1:1"}
        self.assertFalse(baton.gateway_usage_tick())
        raw = baton.TOKEN_USAGE_FILE.read_text(encoding="utf-8")
        self.assertFalse(baton.gateway_usage_tick())
        self.assertEqual(baton.TOKEN_USAGE_FILE.read_text(encoding="utf-8"), raw)

    def test_success_clears_error(self):
        self.config = {"anthropic_gateway_url": "http://127.0.0.1:1"}
        self.assertFalse(baton.gateway_usage_tick())
        self.assertTrue(baton.token_usage_stats()["lastError"])
        self.gateway = FakeGateway()
        self.gateway.payload = {"usage": [], "total": {}}
        self.config = {"anthropic_gateway_url": self.gateway.url}
        self.assertTrue(baton.gateway_usage_tick())
        self.assertIsNone(baton.token_usage_stats()["lastError"])


class ConfigValidationTest(unittest.TestCase):
    def test_url_must_be_http(self):
        data = baton.validate_config_update(
            {"anthropic_gateway_url": " http://gw:8789/ "})
        self.assertEqual(data["anthropic_gateway_url"], "http://gw:8789")
        for bad in ["gw:8789", "ftp://x", 123]:
            with self.assertRaises(baton.RelayError, msg=str(bad)):
                baton.validate_config_update({"anthropic_gateway_url": bad})

    def test_url_empty_clears(self):
        data = baton.validate_config_update({"anthropic_gateway_url": ""})
        self.assertEqual(data["anthropic_gateway_url"], "")

    def test_token_is_string(self):
        data = baton.validate_config_update({"anthropic_gateway_token": " x "})
        self.assertEqual(data["anthropic_gateway_token"], "x")
        with self.assertRaises(baton.RelayError):
            baton.validate_config_update({"anthropic_gateway_token": 1})

    def test_sanitize_hides_token(self):
        out = baton.sanitize_config({
            "anthropic_gateway_url": "http://gw:8789",
            "anthropic_gateway_token": "sekret",
        })
        self.assertEqual(out["anthropic_gateway_url"], "http://gw:8789")
        self.assertTrue(out["anthropicGatewayTokenSet"])
        self.assertNotIn("anthropic_gateway_token", out)


class DeleteRouteTest(unittest.TestCase):
    class Stub:
        def __init__(self):
            self.payload = None

        def send_payload(self, status, payload):
            self.payload = (status, payload)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_usage = baton.USAGE_FILE
        self.orig_token = baton.TOKEN_USAGE_FILE
        baton.USAGE_FILE = Path(self.tmp.name) / "usage.json"
        baton.TOKEN_USAGE_FILE = Path(self.tmp.name) / "token-usage.json"

    def tearDown(self):
        baton.USAGE_FILE = self.orig_usage
        baton.TOKEN_USAGE_FILE = self.orig_token
        self.tmp.cleanup()

    def test_reset_clears_both(self):
        baton.usage_record("ui:send", 1796000000000)
        data, _added = baton.token_usage_merge([entry(1796000000000, "msg_1")])
        baton.save_token_usage(data)
        self.assertEqual(baton.token_usage_stats()["total"]["requests"], 1)
        stub = self.Stub()
        baton._delete_usage(stub, {})
        self.assertEqual(baton.usage_stats()["total"], 0)
        self.assertEqual(baton.token_usage_stats()["total"]["requests"], 0)
        self.assertEqual(stub.payload[0], 200)


if __name__ == "__main__":
    unittest.main()
