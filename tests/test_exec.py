import importlib.machinery
import importlib.util
import tempfile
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


class ExecTest(unittest.TestCase):
    def test_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = baton.run_command(tmp, "echo hello")
            self.assertEqual(res["exit"], 0)
            self.assertIn("hello", res["stdout"])
            self.assertEqual(res["stderr"], "")
            self.assertFalse(res["truncated"])
            self.assertEqual(res["directory"], str(Path(tmp).resolve()))

    def test_exit_code_and_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = baton.run_command(tmp, "echo oops >&2; exit 3")
            self.assertEqual(res["exit"], 3)
            self.assertIn("oops", res["stderr"])

    def test_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = baton.run_command(tmp, "pwd")
            self.assertEqual(res["stdout"].strip(), str(Path(tmp).resolve()))

    def test_empty_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(baton.RelayError):
                baton.run_command(tmp, "   ")

    def test_bad_dir_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.run_command("/no/such/dir-xyz", "echo hi")

    def test_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = baton.EXEC_MAX_BYTES
            baton.EXEC_MAX_BYTES = 100
            try:
                res = baton.run_command(tmp, "seq 1 1000")
            finally:
                baton.EXEC_MAX_BYTES = orig
            self.assertTrue(res["truncated"])
            self.assertLessEqual(len(res["stdout"].encode("utf-8"))
                                 + len(res["stderr"].encode("utf-8")), 100)

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = baton.EXEC_TIMEOUT
            baton.EXEC_TIMEOUT = 1
            try:
                with self.assertRaises(baton.RelayError) as ctx:
                    baton.run_command(tmp, "sleep 30")
                self.assertEqual(ctx.exception.status, 504)
            finally:
                baton.EXEC_TIMEOUT = orig


if __name__ == "__main__":
    unittest.main()
