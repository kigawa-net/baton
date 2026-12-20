import datetime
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

    def test_sleeping_opencode_is_not_a_failure(self):
        url, stop = stub_server({
            "ok": True, "version": "1.2.3",
            "opencode": {"ok": True, "sleeping": True},
        })
        try:
            code, result = health.check(url, "1.2.3", timeout=3)
        finally:
            stop()
        self.assertEqual(code, 0)
        self.assertIn("休止中", health.describe(result))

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


def routed_server(routes):
    """パスごとの (status, headers, payload) を返すサーバー。"""
    from urllib.parse import urlsplit

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server の作法
            path = urlsplit(self.path).path
            status, headers, payload = routes.get(path, (404, {}, b""))
            raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:" + str(server.server_address[1])

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    return base, stop


class OidcHealthTest(unittest.TestCase):
    def health_payload(self):
        return {"ok": True, "version": "1.2.3", "opencode": {"ok": True, "version": "9"}}

    def test_oidc_enabled_and_login_redirects(self):
        base, stop = routed_server({
            "/health": (200, {"Content-Type": "application/json"}, self.health_payload()),
            "/auth/status": (200, {"Content-Type": "application/json"}, {"oidc": True}),
            "/auth/login": (302, {"Location": "https://idp.example/auth?client_id=baton&redirect_uri=x"}, b""),
        })
        try:
            code, result = health.check(base + "/health", "1.2.3", 3, oidc_expected=True)
        finally:
            stop()
        self.assertEqual(code, 0, result)
        self.assertTrue(result["oidc"]["ok"])
        self.assertIn("OIDC 有効", health.describe(result))

    def test_oidc_checked_even_when_stale(self):
        # 版ずれ（更新凍結）でも OIDC 検査を省略しない。
        base, stop = routed_server({
            "/health": (200, {"Content-Type": "application/json"},
                        {"ok": True, "version": "1.2.3",
                         "opencode": {"ok": True, "version": "9"}}),
            "/auth/status": (200, {"Content-Type": "application/json"}, {"oidc": True}),
            "/auth/login": (302, {"Location": "https://idp.example/auth?client_id=baton&redirect_uri=x"}, b""),
        })
        try:
            code, result = health.check(base + "/health", "1.2.4", 3, oidc_expected=True)
        finally:
            stop()
        self.assertEqual(code, 2)
        self.assertTrue(result["oidc"]["ok"])
        self.assertIn("版ずれ", health.describe(result))
        self.assertIn("OIDC 有効", health.describe(result))

    def _oidc_baton_routes(self):
        return {
            "/health": (200, {"Content-Type": "application/json"},
                        {"ok": True, "version": "1.2.3",
                         "opencode": {"ok": True, "version": "9"}}),
            "/auth/status": (200, {"Content-Type": "application/json"}, {"oidc": True}),
            "/auth/login": (302, {"Location": "https://idp.example/auth?client_id=baton&redirect_uri=x"}, b""),
        }

    def test_idp_wellknown_ok(self):
        # IdP の well-known が設定の issuer で応答すれば成功。
        idp_routes = {}
        idp_base, idp_stop = routed_server(idp_routes)
        idp_routes["/.well-known/openid-configuration"] = (
            200, {"Content-Type": "application/json"}, {"issuer": idp_base})
        base, stop = routed_server(self._oidc_baton_routes())
        try:
            code, result = health.check(base + "/health", "1.2.3", 3,
                                        oidc_expected=True, oidc_issuer=idp_base)
        finally:
            stop()
            idp_stop()
        self.assertEqual(code, 0, result)
        self.assertTrue(result["oidc"]["ok"])
        self.assertTrue(result["oidc"]["idp"]["ok"])

    def test_idp_down_is_failure(self):
        # Keycloak の実体が死んでいても baton の 302 は成功するので、
        # well-known の疎通で検知できること。
        base, stop = routed_server(self._oidc_baton_routes())
        try:
            code, result = health.check(base + "/health", "1.2.3", 3,
                                        oidc_expected=True,
                                        oidc_issuer="http://127.0.0.1:1")
        finally:
            stop()
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "oidc-broken")
        self.assertIn("well-known", result["oidc"]["error"])

    def test_idp_issuer_mismatch_is_failure(self):
        # well-known の issuer が設定と違う = 別の IdP を指している。
        idp_base, idp_stop = routed_server({
            "/.well-known/openid-configuration": (
                200, {"Content-Type": "application/json"},
                {"issuer": "https://other.example"}),
        })
        base, stop = routed_server(self._oidc_baton_routes())
        try:
            code, result = health.check(base + "/health", "1.2.3", 3,
                                        oidc_expected=True, oidc_issuer=idp_base)
        finally:
            stop()
            idp_stop()
        self.assertEqual(code, 1)
        self.assertIn("違います", result["oidc"]["error"])

    def test_config_oidc_issuer(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baton.json"
            path.write_text(json.dumps(
                {"oidc": {"issuer": "https://idp.example/"}}), encoding="utf-8")
            self.assertEqual(health.config_oidc_issuer(path), "https://idp.example")
            path.write_text(json.dumps({"oidc": {"client_id": "x"}}), encoding="utf-8")
            self.assertEqual(health.config_oidc_issuer(path), "")
            path.write_text("{", encoding="utf-8")
            self.assertEqual(health.config_oidc_issuer(path), "")

    def test_oidc_broken_login_is_failure(self):
        base, stop = routed_server({
            "/health": (200, {"Content-Type": "application/json"}, self.health_payload()),
            "/auth/status": (200, {"Content-Type": "application/json"}, {"oidc": True}),
            "/auth/login": (500, {"Content-Type": "text/plain"}, b"boom"),
        })
        try:
            code, result = health.check(base + "/health", "1.2.3", 3, oidc_expected=True)
        finally:
            stop()
        self.assertEqual(code, 1)
        self.assertIn("OIDC 異常", health.describe(result))

    def test_oidc_mismatch_is_failure(self):
        base, stop = routed_server({
            "/health": (200, {"Content-Type": "application/json"}, self.health_payload()),
            "/auth/status": (200, {"Content-Type": "application/json"}, {"oidc": False}),
        })
        try:
            code, result = health.check(base + "/health", "1.2.3", 3, oidc_expected=True)
        finally:
            stop()
        self.assertEqual(code, 1)
        self.assertIn("OIDC が設定されているのに無効", result["oidc"]["error"])

    def test_oidc_disabled_ok(self):
        base, stop = routed_server({
            "/health": (200, {"Content-Type": "application/json"}, self.health_payload()),
            "/auth/status": (200, {"Content-Type": "application/json"}, {"oidc": False}),
        })
        try:
            code, result = health.check(base + "/health", "1.2.3", 3, oidc_expected=False)
        finally:
            stop()
        self.assertEqual(code, 0, result)
        self.assertIn("OIDC 無効", health.describe(result))

    def test_config_oidc(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baton.json"
            path.write_text(json.dumps({"oidc": {"issuer": "https://idp"}}), encoding="utf-8")
            self.assertTrue(health.config_oidc(path))
            path.write_text(json.dumps({"oidc": None}), encoding="utf-8")
            self.assertFalse(health.config_oidc(path))
            path.write_text("{", encoding="utf-8")
            self.assertFalse(health.config_oidc(path))


class ShouldRestartTest(unittest.TestCase):
    """自動更新のループが止まって版ずれが解けないときの再起動判定。"""

    def now(self):
        return datetime.datetime(2026, 12, 19, 3, 30,
                                 tzinfo=datetime.timezone(datetime.timedelta(hours=9)))

    def test_frozen_loop_restarts(self):
        update = {"auto": True, "intervalMinutes": 60, "lastCheck": "2026-12-19T02:07"}
        do, reason = health.should_restart(update, "0.10.422", "0.10.424", now=self.now())
        self.assertTrue(do, reason)
        self.assertIn("経過", reason)

    def test_fresh_check_waits_for_next(self):
        update = {"auto": True, "intervalMinutes": 60, "lastCheck": "2026-12-19T03:20"}
        do, reason = health.should_restart(update, "0.10.422", "0.10.424", now=self.now())
        self.assertFalse(do, reason)
        self.assertIn("次のチェック待ち", reason)

    def test_current_version_never_restarts(self):
        update = {"auto": True, "intervalMinutes": 60, "lastCheck": "2026-12-19T02:07"}
        do, reason = health.should_restart(update, "0.10.424", "0.10.424", now=self.now())
        self.assertFalse(do, reason)

    def test_auto_off_never_restarts(self):
        update = {"auto": False, "intervalMinutes": 60, "lastCheck": "2026-12-19T02:07"}
        do, reason = health.should_restart(update, "0.10.422", "0.10.424", now=self.now())
        self.assertFalse(do, reason)

    def test_unreadable_last_check_restarts(self):
        update = {"auto": True, "intervalMinutes": 60, "lastCheck": "bogus"}
        do, reason = health.should_restart(update, "0.10.422", "0.10.424", now=self.now())
        self.assertTrue(do, reason)

    def test_empty_update_never_restarts(self):
        do, reason = health.should_restart({}, "0.10.422", "0.10.424", now=self.now())
        self.assertFalse(do, reason)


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
