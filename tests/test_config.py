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


if __name__ == "__main__":
    unittest.main()
