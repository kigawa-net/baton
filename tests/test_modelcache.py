import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_modelcache", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_modelcache", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)

MODELS_OUT = {"models": [{"id": "gpt", "providerID": "openai"}]}


class ModelsDiskCacheTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.file = pathlib.Path(self.d.name) / "models-last-good.json"
        saver = mock.patch.object(baton, "_MODELS_FILE", self.file)
        saver.start()
        self.addCleanup(saver.stop)
        baton._MODELS_LAST_GOOD.pop(False, None)
        baton._MODELS_LAST_GOOD.pop(True, None)

    def test_save_and_load_roundtrip(self):
        with mock.patch.object(baton, "ROUTING_PERSIST", True):
            baton._MODELS_LAST_GOOD[False] = MODELS_OUT
            baton._MODELS_SAVE_AT = 0.0
            baton._models_save_disk()
            self.assertTrue(self.file.exists())
            baton._MODELS_LAST_GOOD.pop(False, None)
            baton._models_load_disk()
        self.assertEqual(baton._MODELS_LAST_GOOD[False], MODELS_OUT)

    def test_persist_off_writes_nothing(self):
        with mock.patch.object(baton, "ROUTING_PERSIST", False):
            baton._MODELS_LAST_GOOD[False] = MODELS_OUT
            baton._MODELS_SAVE_AT = 0.0
            baton._models_save_disk()
        self.assertFalse(self.file.exists())

    def test_resilient_serves_disk_restored_stale(self):
        # 再起動でメモリが消えても、ファイルの成功一覧で 503 を回避する
        # （2026-12-17、/models の503が14回/9時間の実測）。
        self.file.write_text(json.dumps({"version": 1, "default": MODELS_OUT}), encoding="utf-8")
        baton._models_load_disk()
        error = baton.RelayError("OpenCode に接続できません: timed out", 503)
        with mock.patch.object(baton, "list_models", side_effect=error):
            out = baton.list_models_resilient()
        self.assertTrue(out["stale"])
        self.assertEqual(out["models"], MODELS_OUT["models"])

    def test_resilient_success_saves(self):
        with mock.patch.object(baton, "ROUTING_PERSIST", True), \
                mock.patch.object(baton, "list_models", return_value=MODELS_OUT):
            baton._MODELS_SAVE_AT = 0.0
            out = baton.list_models_resilient()
        self.assertEqual(out, MODELS_OUT)
        self.assertTrue(self.file.exists())


class ErrorLogNoiseTest(unittest.TestCase):
    def test_broken_pipe_is_not_logged_as_cause(self):
        # クライアントのfetch中断（BrokenPipe）はアプリ障害ではないのでノイズにしない。
        self.assertIn(
            "not isinstance(error, (BrokenPipeError, ConnectionResetError))", SOURCE)

    def test_error_response_write_is_guarded(self):
        self.assertIn("except OSError:\n            pass", SOURCE)

    def test_startup_loads_models_disk(self):
        self.assertIn("load_routing_state()\n_models_load_disk()", SOURCE)


if __name__ == "__main__":
    unittest.main()
