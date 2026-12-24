import importlib.machinery
import importlib.util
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


def make_handler():
    handler = object.__new__(baton.Handler)
    handler.server = SimpleNamespace(directory="/tmp")
    return handler


class RewindTest(unittest.TestCase):
    def test_stage(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"messageID": "msg_1", "files": [
                {"file": "a.txt", "status": "modified", "additions": 3, "deletions": 1},
                "broken",
            ]}}
        baton.oc_request = fake
        try:
            out = make_handler().revert_stage("ses_1", "msg_1")
        finally:
            baton.oc_request = orig
        self.assertEqual(calls[0][1], "/api/session/ses_1/revert/stage")
        self.assertEqual(calls[0][2], {"messageID": "msg_1"})
        self.assertEqual(out["messageID"], "msg_1")
        self.assertEqual(len(out["files"]), 1)
        self.assertEqual(out["files"][0]["path"], "a.txt")

    def test_stage_without_files(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"messageID": "msg_1", "files": []}}
        baton.oc_request = fake
        try:
            make_handler().revert_stage("ses_1", "msg_1", files=False)
        finally:
            baton.oc_request = orig
        self.assertEqual(calls[0][1], "/api/session/ses_1/revert/stage")
        self.assertEqual(calls[0][2], {"messageID": "msg_1", "files": False})

    def test_stage_validation(self):
        h = make_handler()
        with self.assertRaises(baton.RelayError):
            h.revert_stage("bad id", "msg_1")
        with self.assertRaises(baton.RelayError):
            h.revert_stage("ses_1", "")

    def test_commit(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path))
            return {}
        baton.oc_request = fake
        try:
            out = make_handler().revert_commit("ses_1")
        finally:
            baton.oc_request = orig
        self.assertTrue(out["ok"])
        self.assertEqual(calls, [("POST", "/api/session/ses_1/revert/commit")])

    def test_clear(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path))
            return None
        baton.oc_request = fake
        try:
            out = make_handler().revert_clear("ses_1")
        finally:
            baton.oc_request = orig
        self.assertTrue(out["ok"])
        self.assertEqual(calls, [("DELETE", "/api/session/ses_1/revert")])


if __name__ == "__main__":
    unittest.main()
