import http.client
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_errlog", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_errlog", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


class ErrorLogLineTest(unittest.TestCase):
    def test_format(self):
        def boom():
            raise RuntimeError("upstream wedged")

        try:
            boom()
        except RuntimeError as error:
            line = baton.error_log_line("GET", "/sessions?limit=50", error)
        self.assertTrue(line.startswith("RuntimeError: upstream wedged ("), line)
        self.assertIn("test_error_log.py", line)
        self.assertTrue(line.endswith("on GET /sessions?limit=50"), line)

    def test_truncated(self):
        error = ValueError("x" * 500)
        line = baton.error_log_line("POST", "/long/path", error, limit=100)
        self.assertLessEqual(len(line), 100)

    def test_no_traceback_is_fine(self):
        # raise 済みでない例外（traceback 無し）でも壊れない
        line = baton.error_log_line("GET", "/x", ValueError("plain"))
        self.assertEqual(line, "ValueError: plain on GET /x")


class FanoutBroadCatchTest(unittest.TestCase):
    """想定外の例外でも1 backend の失敗に留め、マージ（キャッシュfallback）を生かす。"""

    def test_runtime_error_becomes_backend_error(self):
        cfg = {"order": ["main"], "default": "main",
               "backends": {"main": {"url": "http://x/main"}}}
        stack = [
            mock.patch.object(baton, "coldstart_asleep", lambda n: False),
            mock.patch.object(baton, "coldstart_is_target", lambda n: False),
            mock.patch.object(baton, "backend_conn", lambda b: b["url"]),
            mock.patch.object(baton, "_oc_request_to",
                              lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        res = baton._fanout_get(cfg, [("main", "/api/session")], 20)
        data, error = res["main"]
        self.assertIsNone(data)
        self.assertIsInstance(error, baton.RelayError)
        self.assertEqual(error.status, 502)
        self.assertIn("RuntimeError", str(error))


class OcRequestIncompleteReadTest(unittest.TestCase):
    def test_incomplete_read_is_relay_error(self):
        # 応答の途中で切れたとき（132秒 trickle の末路）、RelayError に変換して
        # 呼び出し側のエラー処理（キャッシュfallback等）に渡す。
        with mock.patch.object(baton.urllib.request, "urlopen",
                               lambda *a, **k: (_ for _ in ()).throw(
                                   http.client.IncompleteRead(b"partial"))):
            with self.assertRaises(baton.RelayError) as ctx:
                baton._oc_request_to(("http://127.0.0.1:1", "u", "p"),
                                     "GET", "/api/session", None, 20)
        self.assertEqual(ctx.exception.status, 503)


class ErrorLogWiringTest(unittest.TestCase):
    def test_send_error_json_logs_5xx(self):
        # access log の「500」だけだと原因が消えるので、journal に1行サマリを出す。
        # ただしクライアント中断（BrokenPipe 等）はアプリ障害ではないので除く。
        self.assertIn("if status >= 500 and not expected:", SOURCE)
        # waking（pod起動中）も期待された信号なのでノイズにしない。
        self.assertIn("or (isinstance(error, RelayError) and error.extra.get(\"waking\"))", SOURCE)
        self.assertIn("error_log_line(self.command, self.path, error)", SOURCE)

    def test_send_payload_suppresses_expected_reasons(self):
        # send_payload 側の理由行も expected（BrokenPipe・waking）では出さない。
        # 動画シークなど正常なクライアント切断が「-> 500」と騒ぐのを防ぐ。
        self.assertIn('extra_headers=None, log_reason=True):', SOURCE)
        self.assertIn("if (log_reason and status >= 400 and status != 401", SOURCE)
        self.assertIn("self.send_payload(status, payload, log_reason=not expected)", SOURCE)

    def test_send_error_json_does_not_reply_to_client_disconnect(self):
        # 応答を書いている途中でクライアントが切れた（BrokenPipe）とき、
        # 改めて 500 を送ろうとすると access log に誤った 500 が残る。
        handler = baton.Handler.__new__(baton.Handler)
        handler.path = "/health"
        handler.command = "GET"
        with mock.patch.object(baton.Handler, "send_payload") as send:
            handler.send_error_json(BrokenPipeError(32, "pipe"))
        send.assert_not_called()

    def test_catch_sites(self):
        self.assertIn("http.client.HTTPException", SOURCE)
        self.assertIn("一つの backend の想外の失敗で合成を壊さない", SOURCE)


if __name__ == "__main__":
    unittest.main()
