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


class ConfigTest(unittest.TestCase):
    def test_valid_full(self):
        with tempfile.TemporaryDirectory() as directory:
            data = baton.validate_config_update({
                "host": "192.168.1.242",
                "port": "8788",
                "directory": directory,
                "token": "secret",
                "require_email": "a@example.com",
                "cors": "https://a.example, https://b.example",
                "auto_update": True,
                "update_interval_minutes": "30",
                "repo": "/tmp/baton-repo",
            })
        self.assertEqual(data["port"], 8788)
        self.assertEqual(data["directory"], directory)
        self.assertEqual(data["cors"], ["https://a.example", "https://b.example"])
        self.assertEqual(data["update_interval_minutes"], 30)

    def test_valid_partial(self):
        self.assertEqual(
            baton.validate_config_update({"auto_update": False}, ),
            {"auto_update": False},
        )

    def test_rejects(self):
        cases = [
            {"port": "abc"},
            {"port": 99999},
            {"directory": "/tmp/definitely-missing-dir-xyz"},
            {"require_email": "not-an-email"},
            {"update_interval_minutes": 3},
            {"update_interval_minutes": "x"},
            {"repo": "relative/path"},
            {"unknown_key": 1},
            {"token": 123},
            {},
        ]
        for body in cases:
            with self.assertRaises(baton.RelayError, msg=str(body)):
                baton.validate_config_update(body)

    def test_sanitize_masks_token(self):
        out = baton.sanitize_config({"token": "secret", "port": 8788})
        self.assertEqual(out, {"tokenSet": True, "port": 8788})
        self.assertNotIn("token", out)
        self.assertEqual(baton.sanitize_config({}), {})

    def test_default_model_value(self):
        self.assertEqual(
            baton.validate_config_update({"default_model": "opencode/claude-sonnet"}),
            {"default_model": "opencode/claude-sonnet"})
        self.assertEqual(baton.validate_config_update({"default_model": ""}), {"default_model": ""})
        with self.assertRaises(baton.RelayError):
            baton.validate_config_update({"default_model": "noslash"})
        with self.assertRaises(baton.RelayError):
            baton.validate_config_update({"default_model": 123})

    def test_default_model_resolution(self):
        orig = baton.load_config
        try:
            baton.load_config = lambda: {"default_model": "opencode/claude-sonnet"}
            self.assertEqual(baton.default_model(),
                             {"providerID": "opencode", "id": "claude-sonnet"})
            baton.load_config = lambda: {"default_model": "badvalue"}
            self.assertIsNone(baton.default_model())
            baton.load_config = lambda: {}
            self.assertIsNone(baton.default_model())
            baton.load_config = lambda: {"default_model": "  "}
            self.assertIsNone(baton.default_model())
        finally:
            baton.load_config = orig

    def test_create_session_uses_default(self):
        orig_oc = baton.oc_request
        orig_cfg = baton.load_config
        calls = []
        try:
            baton.load_config = lambda: {"default_model": "opencode/claude-sonnet"}
            def fake(method, path, body=None, timeout=120):
                calls.append(body)
                return {"data": {"id": "ses_new"}}
            baton.oc_request = fake
            with tempfile.TemporaryDirectory() as tmp:
                out = baton.create_session(tmp, "T", None, None)
            self.assertEqual(out["id"], "ses_new")
            self.assertEqual(calls[0]["model"], {"providerID": "opencode", "id": "claude-sonnet"})
            # 明示指定が優先される。
            def fake2(method, path, body=None, timeout=120):
                calls.append(body)
                return {"data": {"id": "ses_new2"}}
            baton.oc_request = fake2
            with tempfile.TemporaryDirectory() as tmp:
                baton.create_session(tmp, "T", None, "p1/m1")
            self.assertEqual(calls[1]["model"], {"providerID": "p1", "id": "m1"})
        finally:
            baton.oc_request = orig_oc
            baton.load_config = orig_cfg


if __name__ == "__main__":
    unittest.main()
