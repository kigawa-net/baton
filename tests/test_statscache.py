import importlib.machinery
import importlib.util
import threading
import time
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


class StatsCacheTest(unittest.TestCase):
    def setUp(self):
        # 前のテストの取得スレッドがまだ動いていると、今回の状態を書き換える
        # （キャッシュを差し替えてもスレッドはグローバルを参照して書く）。
        # 先に終わるのを待ってから初期化する。
        self.wait_idle(timeout=10.0)
        self.orig_oc = baton.oc_request
        self.orig_cache = dict(baton.STATS_CACHE)
        self.orig_refreshing = baton.STATS_REFRESHING
        self.orig_event = baton.STATS_EVENT
        baton.STATS_CACHE = {"at": 0.0, "data": None}
        baton.STATS_REFRESHING = False
        baton.STATS_EVENT = None
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "STATS_CACHE", self.orig_cache)
        self.addCleanup(setattr, baton, "STATS_REFRESHING", self.orig_refreshing)
        self.addCleanup(setattr, baton, "STATS_EVENT", self.orig_event)
        self.addCleanup(self.wait_idle, 10.0)

    def wait_idle(self, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with baton.STATS_COND:
                busy = baton.STATS_REFRESHING and baton.STATS_EVENT is not None
            if not busy:
                return
            time.sleep(0.02)

    def test_fresh_cache_skips_fetch(self):
        baton.STATS_CACHE = {"at": time.time(), "data": {"sessions": 7}}

        def fake(*a, **k):
            raise AssertionError("should not fetch")
        baton.oc_request = fake
        self.assertEqual(baton.opencode_stats(), {"sessions": 7})

    def test_first_call_waits_for_fetch(self):
        def fake(method, path, body=None, timeout=120):
            self.assertIn("/api/experimental/session/stats", path)
            return {"data": {"sessions": 3}}
        baton.oc_request = fake
        self.assertEqual(baton.opencode_stats(), {"sessions": 3})

    def test_stale_cache_returns_old_value_immediately(self):
        old = {"sessions": 1}
        baton.STATS_CACHE = {"at": time.time() - (baton.STATS_TTL + 5), "data": old}
        started = threading.Event()

        def fake(method, path, body=None, timeout=120):
            started.set()
            time.sleep(0.3)
            return {"data": {"sessions": 2}}
        baton.oc_request = fake
        t0 = time.time()
        out = baton.opencode_stats()
        elapsed = time.time() - t0
        self.assertEqual(out, old)
        self.assertLess(elapsed, 0.2, "stale value must be returned without waiting")
        self.wait_idle()
        self.assertEqual(baton.STATS_CACHE["data"], {"sessions": 2})

    def test_failed_refresh_keeps_old_value(self):
        old = {"sessions": 5}
        baton.STATS_CACHE = {"at": time.time() - (baton.STATS_TTL + 5), "data": old}

        def fake(*a, **k):
            raise baton.RelayError("boom", 502)
        baton.oc_request = fake
        self.assertEqual(baton.opencode_stats(), old)
        self.wait_idle()
        self.assertEqual(baton.STATS_CACHE["data"], old)
        # 古い値なので次も取り直しに行く（失敗しても値は残る）
        self.assertEqual(baton.opencode_stats(), old)

    def test_failed_first_call_returns_none(self):
        def fake(*a, **k):
            raise baton.RelayError("boom", 502)
        baton.oc_request = fake
        self.assertIsNone(baton.opencode_stats())
        self.wait_idle()

    def test_concurrent_first_calls_fetch_once(self):
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append(path)
            time.sleep(0.2)
            return {"data": {"sessions": 9}}
        baton.oc_request = fake
        results = []

        def worker():
            results.append(baton.opencode_stats())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.wait_idle()
        self.assertEqual(len(calls), 1, f"expected one fetch, got {len(calls)}")
        self.assertEqual(results, [{"sessions": 9}] * 4)


if __name__ == "__main__":
    unittest.main()
