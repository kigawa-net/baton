"""起動中/休止の状態の永続化（再起動で引き継ぎ、実ファイルはサーバー起動時だけ触る）。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_coldstate", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_coldstate", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ColdStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "coldstart.json"
        patch = mock.patch.object(baton, "COLDSTART_STATE_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        self._reset()
        self.addCleanup(self._reset)

    def _reset(self):
        baton._COLDSTART_STORE.update(on=False, at=0.0, dirty=False)
        for key in ("replicas", "last", "waking", "wakeWindow"):
            baton.COLDSTART[key].clear()

    def test_save_off_until_server_start(self):
        # load（サーバー起動）までは保存しない（テストが実ファイルを触らない理由でもある）。
        baton.coldstart_note("b", 0)
        baton.coldstart_mark("b")
        self.assertFalse(self.path.exists())

    def test_roundtrip(self):
        self.assertFalse(baton.coldstart_state_load())  # ファイルが無くても保存は有効になる
        baton.coldstart_note("b", 0)
        baton.COLDSTART["last"]["b"] = 123.0
        baton.COLDSTART["waking"]["c"] = time.time()
        baton.coldstart_state_save(force=True)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["replicas"]["b"], 0)
        self.assertEqual(raw["last"]["b"], 123.0)
        self.assertIn("c", raw["waking"])

        for key in ("replicas", "last", "waking", "wakeWindow"):
            baton.COLDSTART[key].clear()
        self.assertTrue(baton.coldstart_state_load())
        self.assertEqual(baton.COLDSTART["replicas"].get("b"), 0)
        self.assertEqual(baton.COLDSTART["last"].get("b"), 123.0)
        self.assertIn("c", baton.COLDSTART["waking"])

    def test_memory_wins_over_file(self):
        self.path.write_text(json.dumps({
            "savedAt": time.time(), "replicas": {"b": 0}, "last": {},
            "waking": {}, "wakeWindow": {}}), encoding="utf-8")
        baton.COLDSTART["replicas"]["b"] = 1
        baton.coldstart_state_load()
        self.assertEqual(baton.COLDSTART["replicas"]["b"], 1)

    def test_old_state_is_dropped(self):
        self.path.write_text(json.dumps({
            "savedAt": time.time() - 25 * 3600, "replicas": {"b": 0}, "last": {},
            "waking": {}, "wakeWindow": {}}), encoding="utf-8")
        self.assertFalse(baton.coldstart_state_load())
        self.assertNotIn("b", baton.COLDSTART["replicas"])

    def test_waking_carried_only_within_window(self):
        now = time.time()
        self.path.write_text(json.dumps({
            "savedAt": now, "replicas": {}, "last": {},
            "waking": {"fresh": now - 300, "stale": now - 700},
            "wakeWindow": {"fresh": now - 30, "old": now - 300}}), encoding="utf-8")
        baton.coldstart_state_load()
        self.assertIn("fresh", baton.COLDSTART["waking"])
        self.assertNotIn("stale", baton.COLDSTART["waking"])
        # 窓（240秒）を過ぎた起動指示は引き継がない
        self.assertIn("fresh", baton.COLDSTART["wakeWindow"])
        self.assertNotIn("old", baton.COLDSTART["wakeWindow"])

    def test_saves_are_throttled_and_flushed(self):
        baton.coldstart_state_load()
        baton.coldstart_note("b", 0)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["replicas"]["b"], 0)
        baton.coldstart_note("b", 1)   # 2秒以内は間引き（保留）
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["replicas"]["b"], 0)
        baton.coldstart_state_flush()  # 定期タイマーが保留分を出す
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["replicas"]["b"], 1)

    def test_wake_start_is_saved_immediately(self):
        baton.coldstart_state_load()
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["waking"]["b"] = time.time()
        baton.coldstart_state_save(force=True)
        self.assertIn("b", json.loads(self.path.read_text(encoding="utf-8"))["waking"])


if __name__ == "__main__":
    unittest.main()
