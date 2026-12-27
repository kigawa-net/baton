"""アカウント（API キー）は baton 側の正本で管理し、各 backend へ反映する。"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_acctstore", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_acctstore", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "a",
    "backends": [
        {"name": "a", "url": "http://a:1", "password": "pw"},
        {"name": "b", "url": "http://b:1", "password": "pw"},
    ],
}


class AccountStoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        self.backends_file = self.dir / "backends.json"
        self.backends_file.write_text(json.dumps(CFG), encoding="utf-8")
        self.orig = {name: getattr(baton, name) for name in
                     ("BACKENDS_FILE", "ACCOUNTS_FILE", "_oc_request_to")}
        self.addCleanup(self._restore)
        baton.BACKENDS_FILE = self.backends_file
        baton.ACCOUNTS_FILE = self.dir / "accounts.json"
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton._BACKEND_UP.clear()
        baton._BACKEND_BAD.clear()
        self.calls = []

        def fake(conn, method, path, body=None, timeout=0):
            url = conn[0] if conn else "single"
            self.calls.append((url, method, path, body))
            if getattr(self, "all_down", False):
                raise baton.RelayError("down", 503)
            return {"data": []}

        baton._oc_request_to = fake
        self.patches = [
            mock.patch.object(baton, "load_config",
                              return_value={"coldStart": {"enabled": False}}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def _restore(self):
        for name, value in self.orig.items():
            setattr(baton, name, value)


class AccountStoreTest(AccountStoreBase):
    def item(self, iid, label, key, active=True):
        return baton._account_store_item(iid, label, {"type": "key", "key": key}, active)

    def test_store_file_is_private(self):
        baton._accounts_store_save([self.item("p1", "main", "sk-secret")])
        mode = os.stat(baton.ACCOUNTS_FILE).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        self.assertEqual(baton._accounts_store_load()[0]["label"], "main")

    def test_list_uses_store_when_backend_is_down(self):
        baton._accounts_store_save([self.item("p1", "main", "sk-1234")])
        self.all_down = True
        out = baton.list_accounts()
        self.assertTrue(self.calls)
        self.assertEqual({url for url, _, _, _ in self.calls}, {"http://a:1"})
        self.assertEqual(out["addable"], [])
        self.assertEqual(len(out["accounts"]), 1)
        acc = out["accounts"][0]
        self.assertEqual(acc["integrationID"], "p1")
        self.assertEqual(acc["credentials"][0]["label"], "main")
        self.assertTrue(acc["credentials"][0]["active"])
        self.assertIn("…1234", json.dumps(out, ensure_ascii=False))
        self.assertNotIn("sk-1234", json.dumps(out, ensure_ascii=False))

    def test_apply_backend_deletes_stale_key_but_not_oauth(self):
        def fake(conn, method, path, body=None, timeout=0):
            self.calls.append((conn[0], method, path, body))
            if method == "GET" and path == "/api/credential":
                return {"data": [
                    {"id": "old1", "integrationID": "p1", "label": "gone",
                     "active": True, "value": {"type": "key", "key": "k"}},
                    {"id": "oauth1", "integrationID": "recl", "label": "oauth",
                     "active": True, "value": {"type": "oauth"}},
                ]}
            return {"data": {}}
        baton._oc_request_to = fake
        n = baton._accounts_apply_backend(
            baton.load_backends(), "b", [], timeout=5)
        self.assertEqual(n, 0)
        methods = [(m, p) for _, m, p, _ in self.calls]
        self.assertIn(("DELETE", "/api/credential/old1"), methods)
        self.assertNotIn(("DELETE", "/api/credential/oauth1"), methods)

    def test_syncing_woken_backend_does_not_need_default(self):
        baton._accounts_store_save([self.item("p1", "main", "sk-1", True)])
        baton.coldstart_note("a", 0)  # default が停止中
        self.addCleanup(baton.coldstart_note, "a", None)

        def fake(conn, method, path, body=None, timeout=0):
            self.calls.append((conn[0], method, path, body))
            if conn[0] == "http://b:1" and method == "GET":
                return {"data": []}
            if conn[0] == "http://b:1" and method == "POST":
                return {"data": {"id": "new-b"}}
            raise AssertionError((conn, method, path))
        baton._oc_request_to = fake
        n = baton.sync_credentials_to("b")
        self.assertEqual(n, 1)
        self.assertEqual({url for url, _, _, _ in self.calls}, {"http://b:1"})
        post = [c for c in self.calls if c[1] == "POST"][0]
        self.assertEqual(post[2], "/api/credential")
        self.assertTrue(post[3]["activate"])

    def test_create_persists_even_when_backends_are_asleep(self):
        baton._accounts_store_save([self.item("p1", "old", "sk-old", True)])
        baton.coldstart_note("a", 0)
        baton.coldstart_note("b", 0)
        self.addCleanup(baton.coldstart_note, "a", None)
        self.addCleanup(baton.coldstart_note, "b", None)
        out = baton.create_account({"integrationID": "p1", "label": "new",
                                    "key": "sk-new"})
        self.assertTrue(out["credential"]["id"].startswith("cred_b"))
        stored = baton._accounts_store_load()
        self.assertEqual([(c["label"], c["active"]) for c in stored],
                         [("old", False), ("new", True)])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
