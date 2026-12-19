"""実行中(/active)の直前の集合を baton 側に残し、再起動後も引き継ぐ。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_activestate", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_activestate", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ActiveStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "active-last.json"
        patch = mock.patch.object(baton, "ACTIVE_STATE_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        self._reset()
        self.addCleanup(self._reset)

    def _reset(self):
        baton._ACTIVE_STORE.update(on=False, at=0.0, dirty=False)
        baton._ACTIVE_LAST.clear()

    def test_save_off_until_server_start(self):
        # load（サーバー起動）までは保存しない（テストが実ファイルを触らない理由でもある）。
        baton._ACTIVE_LAST["b"] = (time.time(), {"ses_1": {}})
        self.assertFalse(baton.active_state_save())
        self.assertFalse(self.path.exists())

    def test_roundtrip(self):
        self.assertFalse(baton.active_state_load())  # ファイルが無くても保存は有効になる
        at = time.time()
        baton._ACTIVE_LAST["b"] = (at, {"ses_1": {"time": 1}})
        self.assertTrue(baton.active_state_save(force=True))
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["entries"]["b"][0], at)
        self.assertIn("ses_1", raw["entries"]["b"][1])

        baton._ACTIVE_LAST.clear()
        self.assertTrue(baton.active_state_load())
        self.assertEqual(baton._ACTIVE_LAST["b"][0], at)
        self.assertIn("ses_1", baton._ACTIVE_LAST["b"][1])

    def test_expired_entries_are_not_carried(self):
        self.path.write_text(json.dumps({
            "savedAt": time.time(),
            "entries": {"fresh": [time.time() - 60, {"ses_1": {}}],
                        "stale": [time.time() - 610, {"ses_2": {}}]}}), encoding="utf-8")
        self.assertTrue(baton.active_state_load())
        self.assertIn("fresh", baton._ACTIVE_LAST)
        self.assertNotIn("stale", baton._ACTIVE_LAST)

    def test_memory_wins_over_file(self):
        self.path.write_text(json.dumps({
            "savedAt": time.time(), "entries": {"b": [time.time() - 10, {"ses_old": {}}]}}),
            encoding="utf-8")
        baton._ACTIVE_LAST["b"] = (200.0, {"ses_new": {}})
        baton.active_state_load()
        self.assertEqual(baton._ACTIVE_LAST["b"][1], {"ses_new": {}})

    def test_saves_are_throttled_and_flushed(self):
        baton.active_state_load()
        baton._ACTIVE_LAST["b"] = (time.time(), {"ses_1": {}})
        self.assertTrue(baton.active_state_save())
        baton._ACTIVE_LAST["b"] = (time.time(), {"ses_2": {}})
        self.assertFalse(baton.active_state_save())  # 5秒以内は間引き（保留）
        self.assertNotIn("ses_2", json.loads(self.path.read_text(encoding="utf-8"))
                         ["entries"]["b"][1])
        baton.active_state_flush()  # 定期タイマーが保留分を出す
        self.assertIn("ses_2", json.loads(self.path.read_text(encoding="utf-8"))
                      ["entries"]["b"][1])


class ActiveStateWiringTest(unittest.TestCase):
    def test_server_startup_loads_state(self):
        self.assertIn("active_state_load()", SOURCE)
        idx = SOURCE.index("def main(argv):")
        self.assertIn("active_state_load()", SOURCE[idx:idx + 4000])

    def test_merge_active_saves_after_fetch(self):
        # 取得に成功したら直前の集合を残す（失敗時の穴埋めに使う）。
        self.assertIn("_ACTIVE_LAST[name] = (now, dict((data or {}).get(\"data\") or {}))\n        updated = True",
                      SOURCE)
        self.assertIn("active_state_flush()", SOURCE)

    def test_carry_is_used_on_failure(self):
        # 応答しない backend は直前の集合を引き継ぐ（v0.10.437 の動作が残っている）。
        self.assertIn("ACTIVE_CARRY_SECONDS", SOURCE)
        self.assertIn("not coldstart_asleep(name)", SOURCE)


if __name__ == "__main__":
    unittest.main()
