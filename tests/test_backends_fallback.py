"""DB 障害中は最後に読めた接続先定義を返し続ける（15秒だけ再試行を間引く）。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_bfb", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_bfb", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

RAW = {"default": "b", "backends": [{"name": "b", "url": "http://b:1", "password": "pw"}]}
RAW2 = {"default": "c", "backends": [{"name": "c", "url": "http://c:1", "password": "pw"}]}


class BackendsDbFallbackTest(unittest.TestCase):
    def setUp(self):
        self.cache = {"at": 0.0, "value": None, "retry_at": 0.0}
        self.now = 100.0
        patches = [
            mock.patch.object(baton, "db_enabled", return_value=True),
            mock.patch.object(baton, "_BACKENDS_DB_CACHE", self.cache),
            mock.patch.object(baton.time, "time", side_effect=lambda: self.now),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_first_load_caches_within_ttl(self):
        with mock.patch.object(baton, "read_backends_raw", return_value=RAW) as raw:
            first = baton.load_backends()
            self.now = 102.0
            second = baton.load_backends()
        self.assertEqual(first["default"], "b")
        self.assertIs(second, first)
        self.assertEqual(raw.call_count, 1)

    def test_serves_cached_when_db_fails_and_backs_off(self):
        with mock.patch.object(baton, "read_backends_raw", return_value=RAW):
            self.assertEqual(baton.load_backends()["default"], "b")
        self.now = 110.0  # TTL 切れ
        with mock.patch.object(baton, "read_backends_raw",
                               side_effect=baton.RelayError("refused", 503)) as raw:
            cached = baton.load_backends()
            self.assertEqual(cached["default"], "b")
            self.assertEqual(raw.call_count, 1)
            self.assertEqual(self.cache["retry_at"], 110.0 + baton._BACKENDS_DB_RETRY_S)
            # 再試行までの間は DB を叩かない。
            self.now = 120.0
            self.assertEqual(baton.load_backends()["default"], "b")
            self.assertEqual(raw.call_count, 1)
            # 再試行時刻を過ぎたら読み直し、復旧した値を採用する。
            self.now = 126.0
            raw.side_effect = None
            raw.return_value = RAW2
            self.assertEqual(baton.load_backends()["default"], "c")
            self.assertEqual(raw.call_count, 2)
            self.assertEqual(self.cache["retry_at"], 0.0)

    def test_raises_when_no_cache_yet(self):
        with mock.patch.object(baton, "read_backends_raw",
                               side_effect=baton.RelayError("refused", 503)):
            with self.assertRaises(baton.RelayError):
                baton.load_backends()

    def test_cached_getter_does_not_touch_db(self):
        self.cache["value"] = {"default": "b", "backends": {}, "order": []}
        with mock.patch.object(baton, "read_backends_raw",
                               side_effect=AssertionError("DB を読んだ")):
            self.assertEqual(baton.load_backends_cached()["default"], "b")


if __name__ == "__main__":
    unittest.main()
