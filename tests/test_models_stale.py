import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ModelsStaleTest(unittest.TestCase):
    def setUp(self):
        baton._MODELS_LAST_GOOD.clear()

    def test_returns_last_good_when_unreachable(self):
        good = {"models": [{"providerID": "p", "id": "m"}]}
        with mock.patch.object(baton, "list_models", return_value=good):
            self.assertEqual(baton.list_models_resilient(), good)
        err = baton.RelayError("OpenCode に接続できません", 503)
        with mock.patch.object(baton, "list_models", side_effect=err):
            out = baton.list_models_resilient()
        self.assertEqual(out["models"], good["models"])
        self.assertTrue(out["stale"])

    def test_raises_without_previous_success(self):
        err = baton.RelayError("OpenCode に接続できません", 503)
        with mock.patch.object(baton, "list_models", side_effect=err):
            with self.assertRaises(baton.RelayError):
                baton.list_models_resilient()

    def test_auth_errors_are_not_hidden(self):
        good = {"models": []}
        with mock.patch.object(baton, "list_models", return_value=good):
            baton.list_models_resilient()
        err = baton.RelayError("401", 401)
        with mock.patch.object(baton, "list_models", side_effect=err):
            with self.assertRaises(baton.RelayError):
                baton.list_models_resilient()

    def test_all_models_cached_separately(self):
        with mock.patch.object(baton, "list_models", return_value={"models": [1]}):
            baton.list_models_resilient(all_models=True)
        err = baton.RelayError("x", 503)
        with mock.patch.object(baton, "list_models", side_effect=err):
            with self.assertRaises(baton.RelayError):
                baton.list_models_resilient(all_models=False)


if __name__ == "__main__":
    unittest.main()
