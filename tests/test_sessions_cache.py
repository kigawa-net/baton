import importlib.machinery
import importlib.util
import threading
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


class SessionsInflightTest(unittest.TestCase):
    """進行中の同じ一覧取得に付いていく（single-flight）。

    上流が停滞すると5秒ポーリングごとに新しい取得が積み上がり、20接続先への扇が
    同時に多数走る（実測 2026-12-31 12:05 JST: /sessions が8件滞留し42秒後に一斉返信）。
    """

    def setUp(self):
        baton.invalidate_sessions_cache()

    def test_concurrent_calls_share_one_fetch(self):
        release = threading.Event()
        results = []

        def slow_oc(method, path, timeout=10, **kwargs):
            release.wait(5)
            return {"data": [{"id": "s1"}]}

        def run():
            results.append(baton.fetch_all_sessions({"limit": "50"}))

        with mock.patch.object(baton, "oc_request", side_effect=slow_oc):
            t1 = threading.Thread(target=run)
            t1.start()
            time.sleep(0.2)  # 持ち主が取得に入るまで
            t2 = threading.Thread(target=run)
            t2.start()
            time.sleep(0.2)  # 2本目が進行中の取得に付くまで
            release.set()
            t1.join(5)
            t2.join(5)
        self.assertFalse(t1.is_alive() or t2.is_alive())
        self.assertEqual(results[0], results[1])
        # 上流へは1回だけ見に行く（2回目は1回目の完成を待って受け取る）。
        self.assertEqual(baton._SESSIONS_INFLIGHT, {})

    def test_follower_raises_when_owner_fails(self):
        release = threading.Event()
        errors = []

        def boom(method, path, timeout=10, **kwargs):
            release.wait(5)
            raise baton.RelayError("upstream down", 503)

        def run():
            try:
                baton.fetch_all_sessions({"limit": "50"})
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        with mock.patch.object(baton, "oc_request", side_effect=boom):
            t1 = threading.Thread(target=run)
            t1.start()
            time.sleep(0.2)
            t2 = threading.Thread(target=run)
            t2.start()
            time.sleep(0.2)
            release.set()
            t1.join(5)
            t2.join(5)
        # 空の一覧を返さない（UI の一覧が消えるため）。失敗は例外で伝える。
        self.assertEqual(len(errors), 2)
        self.assertEqual(baton._SESSIONS_INFLIGHT, {})

    def test_invalidation_does_not_join_stale_fetch(self):
        release1 = threading.Event()
        calls = []

        def oc(method, path, timeout=10, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                release1.wait(5)
                return {"data": [{"id": "old"}]}
            return {"data": [{"id": "new"}]}

        result = {}

        def run():
            result["v"] = baton.fetch_all_sessions({"limit": "50"})

        with mock.patch.object(baton, "oc_request", side_effect=oc):
            t1 = threading.Thread(target=run)
            t1.start()
            time.sleep(0.2)  # 1本目が取得に入るまで
            baton.invalidate_sessions_cache()
            fresh = baton.fetch_all_sessions({"limit": "50"})
            release1.set()
            t1.join(5)
        self.assertFalse(t1.is_alive())
        # 無効化の前に始まった取得には付かない（変更後の一覧を取り直す）。
        self.assertEqual([item["id"] for item in fresh], ["new"])
        # 先に始まった1本目は自分の取得の結果（無効化前に取り始めた値）を返す。
        self.assertEqual([item["id"] for item in result["v"]], ["old"])


if __name__ == "__main__":
    unittest.main()
