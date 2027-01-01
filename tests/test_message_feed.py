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
            on=False, request={}, fetch={}, tail={}, want={})
        baton.SESSION_BACKEND.clear()
        self.addCleanup(baton.wake_context, False)
        self.addCleanup(lambda: baton._MESSAGE_FEED.update(
            on=False, request={}, fetch={}, tail={}, want={}))

    def age_feed(self, seconds):
        """配布分を取り直した時刻だけ戻す（古くなった状態を作る）。"""
        with baton._MESSAGE_FEED["lock"]:
            at, limit, msgs = baton._MESSAGE_FEED["tail"][SID]
            baton._MESSAGE_FEED["tail"][SID] = (at - seconds, limit, msgs)
            if SID in baton._MESSAGE_FEED["fetch"]:
                baton._MESSAGE_FEED["fetch"][SID] -= seconds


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

    def test_background_tail_does_not_register_watched(self):
        # 裏の回答待ちチェック（background=True）は「見ている」登録をしない。
        # 登録すると90秒間、定期取り直しが誰も見ていない会話を上流へ取り続ける
        # （実測 2027-01-02: 10分ごとの裏チェックが毎回 1.5〜4.7秒かかっていた）。
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": MSGS}) as oc:
            messages, *_ = baton._fetch_conversation(SID, 15, True, background=True)
        self.assertEqual(oc.call_count, 1)
        self.assertEqual(messages, MSGS)
        self.assertEqual(baton._MESSAGE_FEED["request"], {})
        self.assertFalse(baton.message_feed_due(SID))

    def test_viewing_tail_registers_watched(self):
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": MSGS}):
            baton._fetch_conversation(SID, 15, True)
        self.assertIn(SID, baton._MESSAGE_FEED["request"])

    def test_serves_from_feed_within_freshness(self):
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        self.assertEqual(baton.message_feed_take(SID, 15), MSGS)
        # 古くなったら配らない（取り直しへ回す）。
        self.age_feed(baton.MESSAGE_FEED_MIN)
        self.assertIsNone(baton.message_feed_take(SID, 15))

    def test_stale_feed_is_served_while_refresh_is_pending(self):
        # 鮮度を過ぎても、定期取り直しが進行している間は直前の配布分で応える
        # （上流が遅いときにポーリングが並んで待つと tail が3秒前後かかった）。
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        self.age_feed(baton.MESSAGE_FEED_MIN + 1)
        # 定期取り直し（別スレッド）が進行している間だけ古い配布分で応える。
        with baton.messages_tail_gate(SID) as leader:
            self.assertTrue(leader)
            with mock.patch.object(baton, "message_cache_disk_get") as disk_get, \
                    mock.patch.object(baton, "message_cache_disk_put"), \
                    mock.patch.object(baton, "oc_request",
                                      side_effect=AssertionError("上流を見ない")):
                messages, offline, waking, cached_at = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(messages, MSGS)
        self.assertFalse(offline)
        disk_get.assert_not_called()

    def test_stale_feed_is_refetched_when_nothing_is_in_flight(self):
        # 鮮度を過ぎて、誰も取り直していなければ自分で取り直す。誰も取り直して
        # いない古い配布分を 30 秒まで使い続けると、待機中（15秒おき）のポーリング
        # が 30 秒前の会話を見せ続ける（v0.10.566）。
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        self.age_feed(baton.MESSAGE_FEED_MIN + 1)
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": [{"id": "m2"}]}) as oc:
            messages, *_ = baton._fetch_conversation(SID, 15, True)
        self.assertEqual(oc.call_count, 1)
        self.assertEqual(messages, [{"id": "m2"}])

    def test_too_old_feed_goes_upstream(self):
        baton.message_feed_request(SID, 15)
        baton.message_feed_store(SID, MSGS, 15)
        self.age_feed(baton.MESSAGE_FEED_SERVE_MAX + 1)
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

    def test_new_smaller_page_replaces_stale_bigger_page(self):
        # 鮮度を過ぎた大きいページは、小さくても新しい取り直しで置き換える。
        # 「大きいページを優先して残す」だけだと、開いた直後の先出し（tail=100）が
        # 配布分に残り、そのあとの定期取り直し（15件）は毎回捨てられていた。
        baton.message_feed_store(SID, [{"id": "big"}], 100)
        with baton._MESSAGE_FEED["lock"]:
            at, limit, msgs = baton._MESSAGE_FEED["tail"][SID]
            baton._MESSAGE_FEED["tail"][SID] = (
                at - (baton.MESSAGE_FEED_MIN + 1), limit, msgs)
        baton.message_feed_store(SID, MSGS, 15)
        self.assertEqual(baton.message_feed_take(SID, 15), MSGS)
        self.assertIsNone(baton.message_feed_take(SID, 100))

    def test_fresh_bigger_page_is_kept_over_smaller_page(self):
        # 鮮度内の大きいページは、小さい取り直しで上書きしない（100件で見る
        # 利用者への配布を保つ）。
        baton.message_feed_store(SID, [{"id": "big"}], 100)
        baton.message_feed_store(SID, MSGS, 15)
        self.assertEqual(baton.message_feed_take(SID, 100), [{"id": "big"}])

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

    def test_refresh_fetches_the_page_size_consumers_ask(self):
        # 100件で見る利用者（Discord 連携の巡回など）がいるときは、定期取り直しも
        # 100件で取る。15件で取り直すと「小さいページ」で捨てられて、配布分が
        # 古くなるまで（30秒）その利用者と 15件のポーリングが古い会話を見続ける。
        baton.message_feed_request(SID, 100)
        with mock.patch.object(baton, "coldstart_asleep", return_value=False), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": MSGS}) as oc:
            baton.message_feed_refresh(SID)
        self.assertIn("limit=100", oc.call_args[0][1])
        self.assertEqual(baton.message_feed_take(SID, 100), MSGS)

    def test_refresh_replaces_stale_bigger_page_after_open(self):
        # 開いた直後の先出し（tail=100）のあと、ポーリング（15件）が続くときの
        # 定期取り直しで配布分が新しい会話に置き換わる（実行中の会話が
        # 開いた時点のまま 30 秒止まって見えた）。
        baton.message_feed_request(SID, 100)
        baton.message_feed_store(SID, [{"id": "m1"}, {"id": "m2"}], 100)
        baton.message_feed_request(SID, 15)
        self.age_feed(baton.MESSAGE_FEED_MIN + 1)
        newer = [{"id": "m2"}, {"id": "m3"}]
        with mock.patch.object(baton, "coldstart_asleep", return_value=False), \
                mock.patch.object(baton, "message_cache_disk_put"), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"data": newer}) as oc:
            baton.message_feed_refresh(SID)
        self.assertEqual(oc.call_count, 1)
        self.assertIn("limit=15", oc.call_args[0][1])
        self.assertEqual(baton.message_feed_take(SID, 15), newer)

    def test_requested_page_size_is_forgotten_with_session(self):
        # 見られなくなった会話の要求ページサイズも捨てる（次に見るときは既定）。
        baton.message_feed_request(SID, 100)
        with baton._MESSAGE_FEED["lock"]:
            baton._MESSAGE_FEED["request"][SID] = time.time() - 100
        baton.message_feed_tick()
        self.assertEqual(baton._MESSAGE_FEED["want"], {})


class FeedWiringTest(unittest.TestCase):
    def test_server_starts_feed(self):
        idx = SOURCE.index("def main(argv):")
        block = SOURCE[idx:idx + 6000]
        self.assertIn("message_feed_start()", block)
        self.assertIn("message_feed_loop", block)

    def test_conversation_reads_feed(self):
        # tail の取り直しは配布分を先に見る（上流は baton だけが定期的に見る）。
        # 鮮度内の配布分で応え、鮮度を過ぎたら取り直しの進行中だけ直前の配布分で
        # 応える（MESSAGE_FEED_SERVE_MAX）。誰も取り直していなければ自分で取り直す。
        head = SOURCE[SOURCE.index("def _fetch_conversation("):]
        head = head[:head.index("\ndef _render_conversation(")]
        self.assertIn("served = message_feed_take(session_id, limit)", head)
        self.assertIn("message_feed_take(\n                        session_id, limit, MESSAGE_FEED_SERVE_MAX)", head)
        self.assertIn("message_feed_store(session_id, messages, limit)", head)
        # 「起動して読み込む」（wake=1）は配布分を使わない。
        self.assertIn("if not wake_wanted():\n                served = message_feed_take(session_id, limit)", head)

    def test_background_pending_check_is_marked_bg(self):
        # 裏の回答待ちチェックは bg=1 を付ける（サーバーに「見ている」と
        # 登録させず、定期取り直しを90秒走らせない）。
        idx = SOURCE.index("async function refreshPendingQ()")
        block = SOURCE[idx:idx + 1200]
        self.assertIn('&limit=15&tail=1&bg=1', block)
        view = SOURCE[SOURCE.index("def messages_view(self, query, packed=False):"):]
        view = view[:view.index("queued_now = queued_count_for_session(session_id)")]
        self.assertIn('bg = bool((query.get("bg") or [""])[0])', view)
        self.assertIn("background=bg)", view)


if __name__ == "__main__":
    unittest.main()
