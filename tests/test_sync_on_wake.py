"""起動した backend へ、API キーのアカウントをすぐ複製する。"""
import importlib.machinery
import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_syncwake", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_syncwake", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {"default": "misc", "order": ["misc", "infra"],
       "backends": {"misc": {"url": "http://m"}, "infra": {"url": "http://i"}}}
CRED = {"integrationID": "alibaba-token-plan", "label": "x", "active": True,
        "value": {"type": "key", "key": "k"}}


class SyncOnWakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig_accounts = baton.ACCOUNTS_FILE
        baton.ACCOUNTS_FILE = pathlib.Path(self.tmp.name) / "accounts.json"
        self.addCleanup(setattr, baton, "ACCOUNTS_FILE", self.orig_accounts)

    def test_syncs_missing_credential_to_woken_backend(self):
        calls = []

        def fake(conn, method, path, body=None, timeout=0):
            calls.append((method, path))
            if method == "GET" and conn == "conn-infra":
                return {"data": []}
            if method == "GET":
                return {"data": [CRED]}
            return {"data": {"id": "c1"}}

        with mock.patch.object(baton, "load_backends", return_value=CFG), \
             mock.patch.object(baton, "backend_conn", side_effect=lambda b: "conn-" + ("infra" if b["url"] == "http://i" else "misc")), \
             mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            n = baton.sync_credentials_to("infra")
        self.assertEqual(n, 1)
        self.assertIn(("POST", "/api/credential"), calls)

    def test_default_backend_is_not_a_target(self):
        with mock.patch.object(baton, "load_backends", return_value=CFG):
            self.assertEqual(baton.sync_credentials_to("misc"), 0)

    def test_failure_does_not_break_wake(self):
        with mock.patch.object(baton, "sync_credentials_to", side_effect=RuntimeError("x")):
            baton._credential_sync_after_wake("infra")  # 例外を出さない


if __name__ == "__main__":
    unittest.main()
