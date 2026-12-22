"""最終利用の共有: ほかの pod が受けた操作も、リーダーの停止判定に数える。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_shlast", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_shlast", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class SharedLastTest(unittest.TestCase):
    def setUp(self):
        baton._SHARED_LAST_AT.clear()

    def test_put_is_throttled(self):
        with mock.patch.object(baton, "db_enabled", return_value=True), \
             mock.patch.object(baton, "asset_put") as put:
            baton.coldstart_shared_last_put("misc", 1000.0)
            baton.coldstart_shared_last_put("misc", 1005.0)   # 15 秒未満: 書かない
            baton.coldstart_shared_last_put("misc", 1020.0)   # 15 秒以上: 書く
        self.assertEqual(put.call_count, 2)

    def test_get_roundtrip(self):
        with mock.patch.object(baton, "db_enabled", return_value=True), \
             mock.patch.object(baton, "asset_get", return_value=b"1234.5"):
            self.assertEqual(baton.coldstart_shared_last_get("misc"), 1234.5)

    def test_no_db_means_noop(self):
        with mock.patch.object(baton, "db_enabled", return_value=False), \
             mock.patch.object(baton, "asset_put") as put:
            baton.coldstart_shared_last_put("misc", 1000.0)
            self.assertIsNone(baton.coldstart_shared_last_get("misc"))
        put.assert_not_called()

    def test_get_failure_is_none(self):
        with mock.patch.object(baton, "db_enabled", return_value=True), \
             mock.patch.object(baton, "asset_get", side_effect=RuntimeError("db")):
            self.assertIsNone(baton.coldstart_shared_last_get("misc"))


if __name__ == "__main__":
    unittest.main()
