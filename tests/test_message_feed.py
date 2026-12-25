"""会話の tail を baton が定期的に取り直して配る（ブラウザは配布分を読むだけ）。"""
import importlib.machinery
import importlib.util
import pathlib
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_msgfeed", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_msgfeed", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

SID = "ses_feed_1"
MSGS = [{"id": "m1", "type": "user", "text": "hi"}]


class FeedBase(unittest.TestCase):
    def setUp(self):
        baton._MESSAGE_FEED.update(
            on=False, request={}, fetch={}, tail={})
        baton.SESSION_BACKEND.clear()
        self.addCleanup(baton.wake_context, False)
        self.addCleanup(lambda: baton._MESSAGE_FEED.update(
            on=False, request={}, fetch={}, tail={}))


class FeedOffTest(FeedBase):
    """サーバー起動（message_feed_start）までは従来どおり上流へ直接取りに行く。"""

    def test_take_and_request_are_noop(self):
        self.assertIsNone(baton.message_feed_take(SID, 15))
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        self.assertEqual(baton._MESSAGE_FEED["request"], {})
        self.assertEqual(baton._MESSAGE_FEED["tail"], {})
        self.assertFalse(baton.message_feed_due(SID))

    def test_fetch_conversation_goes_upstream(self):
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": MSGS}) as oc:
            messages, offline, waking, cached_at = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(oc.call_count, 1)
        self.assertEqual(messages, MSGS)
        self.assertFalse(offline)


class FeedOnTest(FeedBase):
    def setUp(self):
        super().setUp()
        baton.message_feed_start()

    def test_serves_from_feed_within_freshness(self):
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        self.assertEqual(baton.message_feed_take(SID, 15), MSGS)
        # 古くなったら配らない（取り直しへ回す）。
        with baton._MESSAGE_FEED["lock"]:
            at, limit, msgs = baton._MESSAGE_FEED["tail"][SID]
            baton._MESSAGE_FEED["tail"][SID] = (at - baton.MESSAGE_FEED_MIN, limit, msgs)
        self.assertIsNone(baton.message_feed_take(SID, 15))

    def test_stale_feed_is_served_while_refresh_is_pending(self):
        # 鮮度を過ぎても、定期取り直しが進行している間は直前の配布分で応える
        # （上流が遅いときにポーリングが並んで待つと tail が3秒前後かかった）。
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        with baton._MESSAGE_FEED["lock"]:
            at, limit, msgs = baton._MESSAGE_FEED["tail"][SID]
            baton._MESSAGE_FEED["tail"][SID] = (
                at - (baton.MESSAGE_FEED_MIN + 1), limit, msgs)
        with mock.patch.object(baton, "message_cache_disk_get") as disk_get, \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=AssertionError("上流を見ない")):
            messages, offline, waking, cached_at = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(messages, MSGS)
        self.assertFalse(offline)
        disk_get.assert_not_called()

    def test_too_old_feed_goes_upstream(self):
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        with baton._MESSAGE_FEED["lock"]:
            at, limit, msgs = baton._MESSAGE_FEED["tail"][SID]
            baton._MESSAGE_FEED["tail"][SID] = (
                at - (baton.MESSAGE_FEED_SERVE_MAX + 1), limit, msgs)
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": [{"id": "m2"}]}) as oc:
            messages, *_ = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(oc.call_count, 1)
        self.assertEqual(messages, [{"id": "m2"}])

    def test_smaller_page_is_not_served(self):
        baton.message_feed_store(SID, MSGS, 15)
        self.assertIsNone(baton.message_feed_take(SID, 50))  # 要求より小さい
        self.assertEqual(baton.message_feed_take(SID, 15), MSGS)

    def test_due_follows_viewer_pace(self):
        now = time.time()
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        # 見ている間は鮮度（MESSAGE_FEED_MIN）おき（取り直した直後はまだ期日でない）。
        self.assertFalse(baton.message_feed_due(SID, now))
        with baton._MESSAGE_FEED["lock"]:
            baton._MESSAGE_FEED["fetch"][SID] = now - (baton.MESSAGE_FEED_MIN + 1)
        self.assertTrue(baton.message_feed_due(SID, now))
        # ポーリングが間隔（15秒）なら、その間は取り直さない。
        with baton._MESSAGE_FEED["lock"]:
            baton._MESSAGE_FEED["request"][SID] = now - 15
            baton._MESSAGE_FEED["fetch"][SID] = now - 14
        self.assertFalse(baton.message_feed_due(SID, now))
        # 90秒見られなくなったら配布を止める。
        with baton._MESSAGE_FEED["lock"]:
            baton._MESSAGE_FEED["request"][SID] = now - 100
        self.assertFalse(baton.message_feed_due(SID, now))

    def test_tick_refreshes_in_parallel(self):
        # 見ている会話が多いとき、1件の遅い上流で後続の取り直しが詰まらない。
        sessions = [f"ses_feed_{i}" for i in range(6)]
        now = time.time()
        with baton._MESSAGE_FEED["lock"]:
            for sid in sessions:
                baton._MESSAGE_FEED["request"][sid] = now
                baton._MESSAGE_FEED["fetch"][sid] = 0.0
        state = {"now": 0, "max": 0}
        lock = baton.threading.Lock()

        def slow_refresh(sid):
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.15)
            with lock:
                state["now"] -= 1

        with mock.patch.object(baton, "message_feed_refresh", side_effect=slow_refresh):
            t0 = time.monotonic()
            baton.message_feed_tick()
            elapsed = time.monotonic() - t0
        self.assertGreater(state["max"], 1)
        self.assertLess(elapsed, 0.8)  # 直列なら 0.9 秒

    def test_tick_continues_after_one_error(self):
        sessions = ["ses_feed_a", "ses_feed_b"]
        now = time.time()
        with baton._MESSAGE_FEED["lock"]:
            for sid in sessions:
                baton._MESSAGE_FEED["request"][sid] = now
                baton._MESSAGE_FEED["fetch"][sid] = 0.0
        calls = []

        def partly_broken(sid):
            calls.append(sid)
            if sid == "ses_feed_a":
                raise RuntimeError("boom")

        with mock.patch.object(baton, "message_feed_refresh", side_effect=partly_broken):
            baton.message_feed_tick()
        self.assertEqual(sorted(calls), sessions)

    def test_tick_prunes_unwatched(self):
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        with baton._MESSAGE_FEED["lock"]:
            baton._MESSAGE_FEED["request"][SID] = time.time() - 100
        baton.message_feed_tick()
        self.assertEqual(baton._MESSAGE_FEED["request"], {})
        self.assertEqual(baton._MESSAGE_FEED["tail"], {})

    def test_conversation_is_served_without_upstream(self):
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        with mock.patch.object(baton, "message_cache_disk_get") as disk_get, \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=AssertionError("上流を見ない")):
            messages, offline, waking, cached_at = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(messages, MSGS)
        self.assertFalse(offline)
        disk_get.assert_not_called()

    def test_wake_bypasses_feed(self):
        # 「起動して読み込む」（wake=1）は配布分を使わず、必ず取り直して起こす。
        baton.message_feed_store(SID, MSGS, 15)
        baton.wake_context(True)
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": [{"id": "m2"}]}) as oc:
            messages, *_ = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(oc.call_count, 1)
        self.assertEqual(messages, [{"id": "m2"}])

    def test_refresh_skips_asleep_backend(self):
        baton.message_feed_request(SID, 15)
        baton.SESSION_BACKEND[SID] = "sleepy"
        with mock.patch.object(baton, "coldstart_asleep", return_value=True), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=AssertionError("起こさない")):
            baton.message_feed_refresh(SID)
        self.assertEqual(baton._MESSAGE_FEED["fetch"], {})  # 取り直していない

    def test_refresh_stores_result(self):
        baton.message_feed_request(SID, 15)
        with mock.patch.object(baton, "coldstart_asleep", return_value=False), \
                mock.patch.object(baton, "message_cache_disk_put") as disk_put, \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": MSGS}) as oc:
            baton.message_feed_refresh(SID)
        self.assertEqual(oc.call_count, 1)
        disk_put.assert_called_once()
        self.assertEqual(baton.message_feed_take(SID, 15), MSGS)


class FeedWiringTest(unittest.TestCase):
    def test_server_starts_feed(self):
        idx = SOURCE.index("def main(argv):")
        block = SOURCE[idx:idx + 6000]
        self.assertIn("message_feed_start()", block)
        self.assertIn("message_feed_loop", block)

    def test_conversation_reads_feed(self):
        # tail の取り直しは配布分を先に見る（上流は baton だけが定期的に見る）。
        # 取り直しの進行中は古い配布分でも応える（MESSAGE_FEED_SERVE_MAX）。
        self.assertIn("message_feed_take(\n                session_id, limit, MESSAGE_FEED_SERVE_MAX)", SOURCE)
        self.assertIn("message_feed_store(session_id, messages, limit)", SOURCE)
        self.assertIn("None if wake_wanted() else message_feed_take", SOURCE)


if __name__ == "__main__":
    unittest.main()
