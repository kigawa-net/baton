"""アカウント（認証情報）の一覧は default の backend から読む。

複数バックエンドではアカウントの DB が backend ごとに別。通常の GET は
default_pick で別の backend に逃げるため、default が停止中・一時的に不調な
ときに別 backend の（同期前・OAuth 未設定の）一覧が出て、設定が消えたように
見えていた。
"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_acctread", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_acctread", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "a",
    "backends": [
        {"name": "a", "url": "http://a:1", "password": "pw"},
        {"name": "b", "url": "http://b:1", "password": "pw"},
    ],
}

PROVIDERS = {"data": [{"id": "p1", "name": "Prov One", "integrationID": "p1"}]}
INTEGRATIONS = {"data": [{"id": "p1", "name": "Prov One",
                          "methods": [{"type": "key", "label": "API key"}]}]}
CREDS_A = {"data": [{"id": "cred_a", "integrationID": "p1", "label": "main",
                     "active": True, "value": {"type": "key", "key": "sk-aaaa1111"}}]}
CREDS_B = {"data": []}


class AccountReadSourceTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.f.write_text(json.dumps(CFG), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        self.orig_file = baton.BACKENDS_FILE
        baton.BACKENDS_FILE = self.f
        self.addCleanup(setattr, baton, "BACKENDS_FILE", self.orig_file)
        self.orig_accounts = baton.ACCOUNTS_FILE
        baton.ACCOUNTS_FILE = pathlib.Path(self.d.name) / "accounts.json"
        self.addCleanup(setattr, baton, "ACCOUNTS_FILE", self.orig_accounts)
        self.orig_up = dict(baton._BACKEND_UP)
        self.orig_bad = dict(baton._BACKEND_BAD)
        baton._BACKEND_UP.clear()
        baton._BACKEND_BAD.clear()
        self.addCleanup(baton._BACKEND_UP.update, self.orig_up)
        self.addCleanup(baton._BACKEND_BAD.clear)
        self.calls = []

        def fake(conn, method, path, body=None, timeout=0):
            url = conn[0]
            self.calls.append((url, method, path))
            if url != "http://a:1":
                return {"data": []}
            if path == "/api/provider":
                return PROVIDERS
            if path == "/api/integration":
                return INTEGRATIONS
            if path == "/api/credential":
                return CREDS_A
            raise AssertionError(path)

        for p in [
            mock.patch.object(baton, "_oc_request_to", side_effect=fake),
            mock.patch.object(baton, "load_config", return_value={"coldStart": {"enabled": False}}),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def test_reads_default_even_when_default_is_marked_down(self):
        # default が warm loop で「落ちている」と見えても、別 backend に逃げない。
        baton._BACKEND_UP["a"] = False
        baton.backend_mark_bad("a")
        out = baton.list_accounts()["accounts"]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["credentials"][0]["label"], "main")
        self.assertTrue(self.calls)
        self.assertEqual({url for url, _, _ in self.calls}, {"http://a:1"})

    def test_all_three_endpoints_go_to_the_same_default(self):
        baton._BACKEND_UP["a"] = False
        baton.list_accounts()
        paths = [path for _, _, path in self.calls]
        self.assertEqual(paths, ["/api/provider", "/api/integration", "/api/credential"])


class AccountWakeSyncTest(unittest.TestCase):
    def test_waking_default_syncs_all_awake_backends(self):
        with mock.patch.object(baton, "load_backends", return_value=CFG), \
             mock.patch.object(baton, "sync_credentials", return_value=2) as sync_all, \
             mock.patch.object(baton, "sync_credentials_to", return_value=1) as sync_one:
            baton._credential_sync_after_wake("a")
        sync_all.assert_called_once_with()
        sync_one.assert_not_called()

    def test_waking_other_backend_syncs_that_backend(self):
        with mock.patch.object(baton, "load_backends", return_value=CFG), \
             mock.patch.object(baton, "sync_credentials", return_value=2) as sync_all, \
             mock.patch.object(baton, "sync_credentials_to", return_value=1) as sync_one:
            baton._credential_sync_after_wake("b")
        sync_one.assert_called_once_with("b")
        sync_all.assert_not_called()


if __name__ == "__main__":
    unittest.main()
