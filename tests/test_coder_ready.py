"""Coder workspace の準備待ち・coder CLI のログイン形式と引用（v0.10.622）。"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import stat
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_coder_ready", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SETTINGS = {"url": "https://c.example", "token": "tok", "user": "kigawa",
            "template": "baton", "app": "opencode", "parameters": {}}
WS = {"id": "ws-1", "name": "s-abcdef12", "owner_name": "kigawa",
      "latest_build": {"transition": "start", "status": "succeeded",
                       "template_version_id": "tv-1"}}


def page(title, reason):
    return (f'<!doctype html><html><head><title>{title}</title></head><body>'
            f'<svg class="coder-svg"></svg><h1>{title}</h1><p>{reason}</p></body></html>')


CONNECTING = page("404 - Application Unavailable",
                  "Agent state is &#34;connecting&#34;, not &#34;connected&#34;")
REFUSED = page("502 - Bad Gateway", "dial tcp [::1]:4096: connect: connection refused")

# 本物と同じく url / session を読み、`--` の後ろを空白でつないでシェルに渡す。
FAKE_CODER = r"""#!/bin/sh
[ -s "$CODER_CONFIG_DIR/url" ] && [ -s "$CODER_CONFIG_DIR/session" ] || {
  echo "You are not logged in." >&2; exit 1; }
while [ "$1" != "--" ]; do shift; done
shift
exec /bin/sh -c "$*"
"""


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = pathlib.Path(tmp.name)
        fake = self.base / "coder"
        fake.write_text(FAKE_CODER, encoding="utf-8")
        fake.chmod(0o755)
        self.conf = self.base / "cli"
        for p in (mock.patch.object(baton, "CODER_BIN", str(fake)),
                  mock.patch.object(baton, "CODER_CONFIG_DIR", str(self.conf))):
            p.start()
            self.addCleanup(p.stop)

    def test_login_files_are_what_the_cli_reads(self):
        baton.coder_cli_config(settings=SETTINGS)
        self.assertEqual((self.conf / "url").read_text(), "https://c.example")
        self.assertEqual((self.conf / "session").read_text(), "tok")
        self.assertEqual(stat.S_IMODE((self.conf / "session").stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in self.conf.iterdir()), ["session", "url"])

    def test_ssh_keeps_script_args_and_stdin(self):
        out = baton._coder_ssh_run(
            "s-abcdef12", 'set -eu\nprintf "[%s][%s]" "$1" "$2"\ncat',
            ["a b", "c'd"], input_data=b"IN", settings=SETTINGS)
        self.assertEqual(out, "[a b][c'd]IN")

    def test_ssh_failure_is_reported(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton._coder_ssh_run("s-abcdef12", "echo bad >&2; exit 3", settings=SETTINGS)
        self.assertIn("bad", str(ctx.exception))

    def test_terminal_command_is_one_quoted_string(self):
        target = self.base / "my dir"
        with mock.patch.object(baton, "coder_settings_for", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_backend_block", return_value=None):
            argv = baton.coder_exec_argv("s-abcdef12", str(target))
        self.assertEqual(len(argv[argv.index("--") + 1:]), 1)
        proc = subprocess.run(argv, input=b"pwd\n", capture_output=True, timeout=20,
                              env=dict(os.environ, HOME=str(self.base)))
        self.assertIn(str(target).encode(), proc.stdout)

    def _start(self, pgrep_rc, args):
        """start スクリプトを、偽の pgrep と start-opencode.sh で実行する。"""
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "pgrep").write_text(f"#!/bin/sh\nexit {pgrep_rc}\n")
        (bin_dir / "pgrep").chmod(0o755)
        run = self.base / "start-opencode.sh"
        run.write_text(f"#!/bin/sh\ntouch {self.base}/started\n")
        run.chmod(0o755)
        script = baton.CODER_START_SCRIPT.replace(
            "/home/kigawa/.local/bin/start-opencode.sh", str(run))
        subprocess.run(["/bin/sh", "-c", script, "sh"] + args, check=True, timeout=20,
                       env={"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        return (self.base / "started").exists()

    def test_start_when_template_did_not(self):
        self.assertTrue(self._start(1, ["1", "1"]))

    def test_start_leaves_running_opencode_alone(self):
        self.assertFalse(self._start(0, ["1", "1"]))


class ProxyTest(unittest.TestCase):
    """実際の HTTP で、準備中の 404/502 → 応答、の順に返すサーバー。"""

    def setUp(self):
        self.replies = []
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.seen.append((self.command, self.path))
                code, body = (outer.replies.pop(0) if len(outer.replies) > 1
                              else outer.replies[0])
                raw = body.encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            do_GET = do_POST = _reply

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        self.conn = baton.BackendConn(self.url, "opencode", "pw",
                                      {"Coder-Session-Token": "tok"})

    def _status(self, method="GET", conn=None):
        with self.assertRaises(baton.RelayError) as ctx:
            baton._oc_request_to(conn or self.conn, method, "/api/session",
                                 {} if method == "POST" else None, 5)
        return ctx.exception

    def test_connecting_page_is_503_without_html(self):
        self.replies = [(404, CONNECTING)]
        error = self._status("POST")
        self.assertEqual(error.status, 503)
        self.assertIn('Agent state is "connecting"', str(error))
        self.assertNotIn("<", str(error))

    def test_real_404_and_other_backends_are_unchanged(self):
        self.replies = [(404, '{"message": "Location not found: /x"}')]
        error = self._status("POST")
        self.assertEqual(error.status, 404)
        self.assertEqual(baton.missing_location(error), "/x")
        self.replies = [(404, CONNECTING)]
        self.assertEqual(self._status(conn=(self.url, "u", "p")).status, 404)

    def test_bad_gateway_write_is_503_only_when_refused(self):
        self.replies = [(502, REFUSED)]
        self.assertEqual(self._status("POST").status, 503)
        self.replies = [(502, page("502 - Bad Gateway", "unexpected EOF"))]
        self.assertEqual(self._status("POST").status, 502)
        self.assertEqual(self._status("GET").status, 503)



class PrepareTest(unittest.TestCase):
    def _create(self, prepare, **kwargs):
        with contextlib.ExitStack() as stack:
            for name, value in (
                    ("read_backends_raw", {"return_value": None}),
                    ("ensure_pod_password", {}),
                    ("_read_pod_password", {"return_value": "pw"}),
                    ("coder_settings", {"return_value": dict(SETTINGS)}),
                    ("coder_workspace_create", {"return_value": WS}),
                    ("coder_app_url", {"return_value": "https://c/x"}),
                    ("_coder_register_backend", {"return_value": None}),
                    ("_coder_prepare_workspace", prepare),
                    ("pods_invalidate", {})):
                patched = stack.enter_context(mock.patch.object(baton, name, **value))
                if name == "_coder_prepare_workspace":
                    self.prepare = patched
            return baton.pod_create_coder("s-abcdef12", wait_password_s=0, **kwargs)

    def test_session_budget_is_shorter_than_the_ui_timeout(self):
        self._create({"return_value": []}, session_pod=True, wait_ready_s=90)
        wait = self.prepare.call_args.kwargs["wait_s"]
        self.assertTrue(100 < wait <= baton.CODER_SESSION_READY_S < 120)

    def test_session_failure_stops_and_is_logged(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(baton.RelayError) as ctx:
            self._create({"side_effect": baton.RelayError("not logged in", 502)},
                         session_pod=True, wait_ready_s=90)
        self.assertEqual(ctx.exception.status, 504)
        self.assertIn("not logged in", str(ctx.exception))
        self.assertIn("s-abcdef12", err.getvalue())

    def test_plain_workspace_failure_is_a_logged_warning(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = self._create({"side_effect": baton.RelayError("boom", 502)},
                                  wait_ready_s=1)
        self.assertIn("seed に失敗しました", " ".join(result["warnings"]))
        self.assertIn("boom", err.getvalue())

    def test_prepare_starts_opencode_after_seed(self):
        calls = []
        with mock.patch.object(baton, "coder_seed",
                               side_effect=lambda *a, **k: calls.append("seed") or []), \
                mock.patch.object(baton, "coder_start_opencode",
                                  side_effect=lambda *a, **k: calls.append("start")), \
                mock.patch.object(baton, "_coder_ssh_run",
                                  side_effect=lambda *a, **k: calls.append("ready")):
            baton._coder_prepare_workspace("s-abcdef12", wait_s=10)
        self.assertEqual(calls, ["seed", "start", "ready"])


if __name__ == "__main__":
    unittest.main()
