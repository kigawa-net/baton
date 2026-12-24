import importlib.machinery
import importlib.util
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def make_fake(active_ids, calls):
    def fake(method, path, body=None, timeout=120):
        calls.append(path)
        if path == "/api/session/active":
            return {"data": {sid: True for sid in active_ids}}
        raise AssertionError(f"unexpected: {method} {path}")

    return fake


def make_fake_inbox(calls):
    def fake(method, path, body=None, timeout=120):
        calls.append(path)
        if path.endswith("/inbox"):
            return {"data": []}
        raise AssertionError(f"unexpected: {method} {path}")

    return fake


class ActiveCacheTest(unittest.TestCase):
    def setUp(self):
        baton.active_cache_invalidate()

    def test_same_fn_reuses_within_ttl(self):
        # 一覧・表示のたびに上流へ問うと tail ポーリングのたびに /active が飛ぶ。
        # 同じ oc_request（本番は同一関数）の間は 2秒 TTL で間引く。
        calls = []
        baton.oc_request = make_fake({"ses_1"}, calls)
        try:
            first = baton.active_session_ids()
            second = baton.active_session_ids()
        finally:
            baton.oc_request = baton.__dict__.get("_orig_oc", baton.oc_request)
        self.assertEqual(first, {"ses_1"})
        self.assertEqual(second, {"ses_1"})
        self.assertEqual(len(calls), 1)

    def test_expired_ttl_refetches(self):
        calls = []
        baton.oc_request = make_fake({"ses_1"}, calls)
        baton.active_session_ids()
        baton._ACTIVE_CACHE["at"] = time.time() - baton._ACTIVE_CACHE_TTL - 0.1
        baton.oc_request = make_fake({"ses_1", "ses_2"}, calls)
        ids = baton.active_session_ids()
        self.assertEqual(ids, {"ses_1", "ses_2"})
        self.assertEqual(len(calls), 2)

    def test_swapped_fn_bypasses_cache(self):
        # テストが oc_request を差し替えたらキャッシュを使わない（他テストを汚さない）。
        calls1, calls2 = [], []
        baton.oc_request = make_fake({"ses_1"}, calls1)
        baton.active_session_ids()
        baton.oc_request = make_fake({"ses_9"}, calls2)
        ids = baton.active_session_ids()
        self.assertEqual(ids, {"ses_9"})
        self.assertEqual(len(calls2), 1)

    def test_error_keeps_last_ids_and_no_failure_cache(self):
        calls = []
        baton.oc_request = make_fake({"ses_1"}, calls)
        baton.active_session_ids()

        def broken(method, path, body=None, timeout=120):
            calls.append(path)
            raise baton.RelayError("upstream down", 503)

        baton.oc_request = broken
        self.assertEqual(baton.active_session_ids(), {"ses_1"})
        self.assertEqual(baton.active_session_ids(), {"ses_1"})
        # 失敗は覚えないので、直後の呼び出しも上流を試す（2回とも broken を通る）
        self.assertEqual(calls[-2:], ["/api/session/active", "/api/session/active"])

    def test_invalidate(self):
        calls = []
        baton.oc_request = make_fake({"ses_1"}, calls)
        baton.active_session_ids()
        baton.active_cache_invalidate()
        baton.active_session_ids()
        self.assertEqual(len(calls), 2)

    def test_active_fetch_uses_short_timeout(self):
        # 上流の1接続先が遅いだけで tail が5秒待たないよう、active の待ちを短くする。
        seen = []

        def fake(method, path, body=None, timeout=120):
            seen.append(timeout)
            return {"data": {}}

        orig = baton.oc_request
        baton.oc_request = fake
        try:
            baton.active_session_ids()
        finally:
            baton.oc_request = orig
        self.assertEqual(seen, [baton.ACTIVE_CACHE_TIMEOUT])


class InboxCacheTest(unittest.TestCase):
    def setUp(self):
        baton.inbox_cache_invalidate()

    def test_reuses_within_ttl_per_session(self):
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append(path)
            if path.endswith("/inbox"):
                return {"data": []}
            raise AssertionError(f"unexpected: {path}")

        orig = baton.oc_request
        baton.oc_request = fake
        try:
            baton.session_inbox_cached("ses_a")
            baton.session_inbox_cached("ses_a")
            baton.session_inbox_cached("ses_b")
        finally:
            baton.oc_request = orig
        self.assertEqual(len(calls), 2)  # ses_a は1回、ses_b は別鍵で1回
        self.assertEqual(calls[0].endswith("/inbox"), True)

    def test_swapped_fn_bypasses_cache(self):
        # テストが oc_request を差し替えたらキャッシュを使わない（他テストを汚さない）。
        calls1, calls2 = [], []
        baton.oc_request = make_fake_inbox(calls1)
        baton.session_inbox_cached("ses_a")
        baton.oc_request = make_fake_inbox(calls2)
        baton.session_inbox_cached("ses_a")
        self.assertEqual(len(calls2), 1)

    def test_invalidate_one(self):
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append(path)
            return {"data": []}

        orig = baton.oc_request
        baton.oc_request = fake
        try:
            baton.session_inbox_cached("ses_a")
            baton.inbox_cache_invalidate("ses_a")
            baton.session_inbox_cached("ses_a")
            baton.session_inbox_cached("ses_b")
        finally:
            baton.oc_request = orig
        self.assertEqual(len(calls), 3)

    def test_cached_fetch_short_timeout_and_stale_fallback(self):
        seen = []
        state = {"fail": False, "orig": baton.oc_request}

        def fake(method, path, body=None, timeout=120):
            seen.append(timeout)
            if state["fail"]:
                raise baton.RelayError("down", 503)
            return {"data": [{"id": "m1", "time": {"created": 1}, "payload": {}}]}

        baton.oc_request = fake
        try:
            first = baton.session_inbox_cached("ses_a")
            baton._INBOX_CACHE["ses_a"]["at"] = 0
            state["fail"] = True
            second = baton.session_inbox_cached("ses_a")
        finally:
            baton.oc_request = state["orig"]
        self.assertEqual(seen, [baton.INBOX_CACHE_TIMEOUT, baton.INBOX_CACHE_TIMEOUT])
        self.assertEqual(second, first)


class PollCacheWiringTest(unittest.TestCase):
    def test_messages_view_uses_cached_inbox(self):
        # tail ポーリングの直列待ち（message 30秒＋active 10秒＋inbox 15秒）が
        # 50.1秒 固まりになっていた。表示経路はキャッシュ版を使う。
        self.assertIn('inbox = session_inbox_cached(session_id)["inbox"]', SOURCE)

    def test_inbox_endpoint_stays_live(self):
        # 送信待ちの開封（/inbox）は取消し直後に古い一覧を見ないよう素のまま。
        # （表示経路とは別に、GET のルートでは cached でない方を使う）
        self.assertIn('view = session_model if parts[2] == "model" else session_inbox',
                      SOURCE)
        self.assertNotIn("session_inbox_cached(parts[1])", SOURCE)


if __name__ == "__main__":
    unittest.main()
