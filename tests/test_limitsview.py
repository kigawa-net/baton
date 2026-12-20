"""表示用の上限取得（stale-while-revalidate）。

/usage/limits は OpenCode の集計中だと20秒近く塞がる。表示は待たせず、
古い値も先に返して裏で取り直す（バッジが5分間古いままなのを防ぐ）。
"""
import importlib.machinery
import importlib.util
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_limitsview", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_limitsview", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_cache = {"at": 0.0, "limits": None}
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()


class UsageLimitsViewTest(unittest.TestCase):
    def setUp(self):
        self.orig = baton.oc_request
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton._LIMITS_REFRESHING = False
        self.addCleanup(setattr, baton, "oc_request", self.orig)
        self.addCleanup(setattr, baton, "_limit_cache", {"at": 0.0, "limits": None})
        self.addCleanup(self.wait_idle)

    def wait_idle(self, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with baton._LIMITS_COND:
                if not baton._LIMITS_REFRESHING:
                    return
            time.sleep(0.02)

    def test_first_call_waits_for_fetch(self):
        def fake(method, path, body=None, timeout=120):
            self.assertIn("/api/experimental/usage/limits", path)
            return {"go": {"weekly": {"percent": 10}}}
        baton.oc_request = fake
        out = baton.usage_limits_view()
        self.assertEqual(out["limits"], {"go": {"weekly": {"percent": 10}}})
        self.assertFalse(out["stale"])

    def test_fresh_cache_skips_fetch(self):
        baton._limit_cache = {"at": time.time(), "limits": {"go": {}}}

        def fake(*a, **k):
            raise AssertionError("should not fetch")
        baton.oc_request = fake
        out = baton.usage_limits_view()
        self.assertEqual(out["limits"], {"go": {}})
        self.assertFalse(out["stale"])

    def test_stale_cache_returns_old_value_immediately(self):
        old = {"go": {"weekly": {"percent": 90}}}
        baton._limit_cache = {"at": time.time() - (baton.LIMIT_STATE_TTL + 5),
                              "limits": old}
        started = threading.Event()

        def fake(method, path, body=None, timeout=120):
            started.set()
            time.sleep(0.3)
            return {"go": {"weekly": {"percent": 42}}}
        baton.oc_request = fake
        t0 = time.time()
        out = baton.usage_limits_view()
        elapsed = time.time() - t0
        self.assertEqual(out["limits"], old)
        self.assertTrue(out["stale"], "古い値を返したことは分かるようにする")
        self.assertLess(elapsed, 0.2, "stale value must be returned without waiting")
        self.wait_idle()
        self.assertEqual(baton._limit_cache["limits"],
                         {"go": {"weekly": {"percent": 42}}})

    def test_first_call_failure_is_stale(self):
        # 初回に取れなければ「古い」扱いにして、クライアントに再取得させる。
        def fake(*a, **k):
            raise baton.RelayError("down", 503)
        baton.oc_request = fake
        out = baton.usage_limits_view()
        self.assertIsNone(out["limits"])
        self.assertTrue(out["stale"])
        self.wait_idle()

    def test_recent_failure_does_not_block_next_call(self):
        # 失敗の直後は cached が None のままでも待たない。
        # 待つと上流の 20 秒タイムアウトがその場の全リクエストに連鎖する
        # （2026-12-21 の本番実測: /usage/limits の 20 秒が連続）。
        calls = []

        def fake(*a, **k):
            calls.append(1)
            raise baton.RelayError("down", 503)
        baton.oc_request = fake
        out = baton.usage_limits_view()  # 初回は待つ（失敗する）
        self.assertTrue(out["stale"])
        self.wait_idle()
        self.assertEqual(len(calls), 1)

        started = time.time()
        out2 = baton.usage_limits_view()  # 直後の2回目は待たない
        elapsed = time.time() - started
        self.assertTrue(out2["stale"])
        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(calls), 1)  # 取り直しも走らせない

    def test_failure_keeps_old_value(self):
        old = {"go": {"weekly": {"percent": 90}}}
        baton._limit_cache = {"at": time.time() - (baton.LIMIT_STATE_TTL + 5),
                              "limits": old}

        def fake(*a, **k):
            raise baton.RelayError("down", 503)
        baton.oc_request = fake
        out = baton.usage_limits_view()
        self.assertEqual(out["limits"], old)
        self.wait_idle()
        # 失敗しても古い値は消えない。
        self.assertEqual(baton._limit_cache["limits"], old)

    def test_refresh_notes_limits(self):
        baton._limit_cache = {"at": time.time() - (baton.LIMIT_STATE_TTL + 5),
                              "limits": {"go": {}}}
        until = int(time.time() * 1000) + 3600_000
        limited = {"go": {"weekly": {"limited": True, "resetsAt": until}}}

        def fake(method, path, body=None, timeout=120):
            return limited
        baton.oc_request = fake
        baton.usage_limits_view()
        self.wait_idle()
        # 自動モデル切り替えの記録が裏で更新される（従来ルートと同じ）。
        self.assertEqual(baton._limit_state["providers"].get("opencode-go"), until)


class RouteWiringTest(unittest.TestCase):
    def test_route_uses_view(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn('"/usage/limits": _get_usage_limits,', source)
        self.assertIn("view = usage_limits_view()", source)
        self.assertIn('{"limits": view["limits"], "stale": view["stale"]', source)


if __name__ == "__main__":
    unittest.main()
