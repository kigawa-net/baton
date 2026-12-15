import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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


def make_handler(directory="/tmp"):
    handler = object.__new__(baton.Handler)
    handler.server = SimpleNamespace(directory=directory)
    return handler


class MoveSessionTest(unittest.TestCase):
    def test_move_ok(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {}}
        baton.oc_request = fake
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = make_handler().move_session("ses_1", tmp)
                target = str(Path(tmp).resolve())
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_1", "directory": target})
        # 未配信の fork-notice は無いので削除は呼ばず、最後に移動する。
        self.assertFalse([c for c in calls if c[0] == "DELETE"])
        self.assertEqual(calls[-1], ("POST", "/api/session/ses_1/move", {"directory": target}))

    def test_move_bad_session(self):
        with self.assertRaises(baton.RelayError):
            make_handler().move_session("bad id", "/tmp")

    def test_move_missing_dir(self):
        with self.assertRaises(baton.RelayError):
            make_handler().move_session("ses_1", "")
        with self.assertRaises(baton.RelayError):
            make_handler().move_session("ses_1", None)

    def test_move_nonexistent_dir(self):
        with self.assertRaises(baton.RelayError):
            make_handler().move_session("ses_1", "/no/such/dir-xyz")


if __name__ == "__main__":
    unittest.main()
