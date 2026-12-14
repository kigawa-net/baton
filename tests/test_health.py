import importlib.util
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("health", ROOT / "scripts" / "health.py")
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


def stub_server(payload, status=200):
    """固定の JSON を返すサーバーを立てて (url, 停止関数) を返す。"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server の作法
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/health"

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    return url, stop


class HealthTest(unittest.TestCase):
    def test_ok(self):
        url, stop = stub_server({
            "ok": True, "version": "1.2.3",
            "opencode": {"ok": True, "version": "9.9.9"},
        })
        try:
            code, result = health.check(url, "1.2.3", timeout=3)
        finally:
            stop()
        self.assertEqual(code, 0)
        self.assertEqual(result["version"], "1.2.3")
        self.assertIn("baton 正常", health.describe(result))

    def test_stale_version(self):
        url, stop = stub_server({
            "ok": True, "version": "1.2.3",
            "opencode": {"ok": True, "version": "9.9.9"},
        })
        try:
            code, result = health.check(url, "1.2.4", timeout=3)
        finally:
            stop()
        self.assertEqual(code, 2)
        self.assertIn("版ずれ", health.describe(result))
        self.assertIn("1.2.4", health.describe(result))

    def test_down(self):
        # 誰も待ち受けていないポート。
        code, result = health.check("http://127.0.0.1:1/health", "1.2.3", timeout=1)
        self.assertEqual(code, 1)
        self.assertIn("応答なし", health.describe(result))

    def test_opencode_down_is_warning(self):
        url, stop = stub_server({
            "ok": True, "version": "1.2.3",
            "opencode": {"ok": False, "error": "接続できません"},
        })
        try:
            code, result = health.check(url, "1.2.3", timeout=3)
        finally:
            stop()
        self.assertEqual(code, 0)
        self.assertIn("opencode に繋がりません", health.describe(result))

    def test_strict_makes_opencode_failure_fatal(self):
        url, stop = stub_server({
            "ok": True, "version": "1.2.3",
            "opencode": {"ok": False, "error": "接続できません"},
        })
        try:
            import contextlib
            import io

            with contextlib.redirect_stdout(io.StringIO()):
                code = health.main(["--url", url, "--strict", "--json", "--timeout", "3",
                                    "--expected", "1.2.3"])
        finally:
            stop()
        self.assertEqual(code, 1)


class VersionAndConfigTest(unittest.TestCase):
    def test_repo_version_matches_baton(self):
        expected = ""
        for line in (ROOT / "baton").read_text(encoding="utf-8").splitlines():
            if line.startswith("VERSION = "):
                expected = line.split("=", 1)[1].strip().strip('"')
                break
        self.assertTrue(expected)
        self.assertEqual(health.repo_version(ROOT), expected)

    def test_wildcard_host_reads_as_loopback(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baton.json"
            path.write_text(json.dumps({"host": "0.0.0.0", "port": 9000}), encoding="utf-8")
            self.assertEqual(health.config_host_port(path), ("127.0.0.1", 9000))

    def test_broken_config_falls_back(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baton.json"
            path.write_text("{", encoding="utf-8")
            self.assertEqual(health.config_host_port(path), ("127.0.0.1", 8788))


if __name__ == "__main__":
    unittest.main()
