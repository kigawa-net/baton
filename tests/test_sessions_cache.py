import importlib.machinery
import importlib.util
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SessionsCacheTest(unittest.TestCase):
    """一覧の取得を短時間だけ共有する（15秒ポーリングの2回に1回は上流を見ない）。"""

    def setUp(self):
        baton.invalidate_sessions_cache()

    def test_second_call_served_from_cache(self):
        with mock.patch.object(baton, "oc_request",
                               return_value={"data": [{"id": "s1"}]}) as oc:
            first = baton.fetch_all_sessions({"limit": "50", "order": "desc"})
            second = baton.fetch_all_sessions({"limit": "50", "order": "desc"})
        self.assertEqual(oc.call_count, 1)
        self.assertEqual(first, second)

    def test_invalidate_refetches(self):
        with mock.patch.object(baton, "oc_request",
                               return_value={"data": [{"id": "s1"}]}) as oc:
            baton.fetch_all_sessions({"limit": "50"})
            baton.invalidate_sessions_cache()
            baton.fetch_all_sessions({"limit": "50"})
        self.assertEqual(oc.call_count, 2)

    def test_ttl_expiry_refetches(self):
        with mock.patch.object(baton, "oc_request", return_value={"data": []}) as oc:
            baton.fetch_all_sessions({"limit": "50"})
            baton._SESSIONS_CACHE["at"] = time.time() - (baton.SESSIONS_CACHE_TTL + 1)
            baton.fetch_all_sessions({"limit": "50"})
        self.assertEqual(oc.call_count, 2)

    def test_different_params_not_shared(self):
        with mock.patch.object(baton, "oc_request", return_value={"data": []}) as oc:
            baton.fetch_all_sessions({"limit": "50", "order": "desc"})
            baton.fetch_all_sessions({"limit": "50", "archived": "all"})
        self.assertEqual(oc.call_count, 2)

    def test_ttl_is_longer_than_polling(self):
        # 一覧のポーリングは15秒。2回に1回は上流を見ないので、TTLはそれを超える。
        self.assertGreater(baton.SESSIONS_CACHE_TTL, 15.0)


class SessionsCacheWiringTest(unittest.TestCase):
    def test_mutations_invalidate(self):
        # セッションの変更を伴う操作は、古い一覧を返さないよう必ず捨てる。
        for sig in ("def create_session_route(self, body):",
                    "def update_session(self, session_id, body):",
                    "def delete_session(self, session_id):",
                    "def repair_orphan_sessions(self, body):",
                    "def answer_question_route(self, body):"):
            idx = SOURCE.index(sig)
            block = SOURCE[idx:idx + 220]
            self.assertIn("invalidate_sessions_cache()", block, sig)
        # 送信で updated が変わる（一覧の並び・時刻）。
        idx = SOURCE.index("def prompt(self, body, *, queue_on_unavailable=False):")
        block = SOURCE[idx:idx + 300]
        self.assertIn("invalidate_sessions_cache()", block)


if __name__ == "__main__":
    unittest.main()
