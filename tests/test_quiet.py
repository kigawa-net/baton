import contextlib
import importlib.machinery
import importlib.util
import io
import unittest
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


class QuietDisconnectTest(unittest.TestCase):
    """ブラウザの切断は journal を汚さない（Range 中断の ConnectionReset）。"""

    def run_handler(self, exc):
        server = baton.Server(("127.0.0.1", 0), baton.Handler)
        self.addCleanup(server.server_close)
        try:
            raise exc
        except Exception:
            out = io.StringIO()
            with contextlib.redirect_stderr(out):
                server.handle_error(None, ("127.0.0.1", 12345))
            return out.getvalue()

    def test_reset_is_quiet(self):
        self.assertEqual(self.run_handler(ConnectionResetError(104, "reset")), "")

    def test_broken_pipe_is_quiet(self):
        self.assertEqual(self.run_handler(BrokenPipeError(32, "pipe")), "")

    def test_other_errors_still_reported(self):
        out = self.run_handler(ValueError("boom"))
        self.assertIn("ValueError", out)


if __name__ == "__main__":
    unittest.main()
