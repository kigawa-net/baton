import importlib.machinery
import importlib.util
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_bodyrunning", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_bodyrunning", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False


def tool_part(status="running", executed=False, name="shell"):
    return {"type": "tool", "id": "call_1", "name": name, "executed": executed,
            "state": {"status": status}}


def live_messages():
    return [{"type": "assistant", "id": "m1", "content": [tool_part()]}]


class MessagesHaveLiveWorkTest(unittest.TestCase):
    def test_live_tool(self):
        self.assertTrue(baton.messages_have_live_work(live_messages()))

    def test_no_messages(self):
        self.assertFalse(baton.messages_have_live_work(None))
        self.assertFalse(baton.messages_have_live_work([]))

    def test_completed_tool(self):
        done = [{"type": "assistant", "id": "m1",
                 "content": [tool_part(status="completed", executed=True)]}]
        self.assertFalse(baton.messages_have_live_work(done))

    def test_question_wait_is_not_live_work(self):
        q = [dict(tool_part(), name="question")]
        self.assertFalse(baton.messages_have_live_work(
            [{"type": "assistant", "id": "m1", "content": q}]))


class SessionRunningFromMessagesTest(unittest.TestCase):
    """本文の実行中判定を一覧の active と同じ根拠にする。"""

    def setUp(self):
        baton._SESSION_INDEX["by_id"].clear()

    def tearDown(self):
        baton._SESSION_INDEX["by_id"].clear()

    def seed(self, busy, idle, updated_ago_ms=60_000):
        now_ms = int(time.time() * 1000)
        baton.index_sessions([{"id": "ses_1", "time": {
            "busy": busy, "idle": idle,
            "updated": now_ms - updated_ago_ms}}])
        return now_ms

    def test_in_active_set(self):
        self.assertTrue(baton.session_running_from_messages(
            "ses_1", {"ses_1"}, live_messages()))

    def test_not_in_active_without_index(self):
        # 索引が無ければ /active のみ（従来どおり）。
        self.assertFalse(baton.session_running_from_messages(
            "ses_1", set(), live_messages()))

    def test_live_tool_with_recent_update(self):
        # /active に無くても、一覧と同じ根拠（最近の更新＋未完了ツール）なら実行中。
        # busy は古い（90秒超）ので busy 判定ではなくツールと更新で拾う。
        now_ms = int(time.time() * 1000)
        now_ms = self.seed(busy=now_ms - 600_000, idle=0)
        self.assertTrue(baton.session_running_from_messages(
            "ses_1", set(), live_messages(), now_ms))

    def test_fresh_busy_without_live_tool(self):
        # 開始直後（busy > idle が新しい）でツールがまだ無くても実行中
        # （一覧の session_is_running と同じ根拠）。
        now_ms = int(time.time() * 1000)
        now_ms = self.seed(busy=now_ms - 30_000, idle=0)
        done = [{"type": "assistant", "id": "m1",
                 "content": [tool_part(status="completed", executed=True)]}]
        self.assertTrue(baton.session_running_from_messages(
            "ses_1", set(), done, now_ms))

    def test_finished_session_ignores_stale_tool(self):
        now_ms = int(time.time() * 1000)
        now_ms = self.seed(busy=now_ms - 600_000, idle=now_ms - 300_000)
        self.assertFalse(baton.session_running_from_messages(
            "ses_1", set(), live_messages(), now_ms))

    def test_old_updated_ignores_stale_tool(self):
        now_ms = self.seed(busy=0, idle=0, updated_ago_ms=10 * 60_000)
        self.assertFalse(baton.session_running_from_messages(
            "ses_1", set(), live_messages(), now_ms))

    def test_no_live_work(self):
        now_ms = self.seed(busy=0, idle=0)
        done = [{"type": "assistant", "id": "m1",
                 "content": [tool_part(status="completed", executed=True)]}]
        self.assertFalse(baton.session_running_from_messages(
            "ses_1", set(), done, now_ms))

    def test_archived_and_offline(self):
        now_ms = int(time.time() * 1000)
        baton.index_sessions([
            {"id": "ses_a", "time": {"busy": 0, "idle": 0,
                                     "updated": now_ms - 60_000, "archived": now_ms}},
            {"id": "ses_b", "time": {"busy": 0, "idle": 0,
                                     "updated": now_ms - 60_000}, "offline": True},
        ])
        self.assertFalse(baton.session_running_from_messages(
            "ses_a", set(), live_messages(), now_ms))
        self.assertFalse(baton.session_running_from_messages(
            "ses_b", set(), live_messages(), now_ms))

    def test_stale_index_entry_is_ignored(self):
        now_ms = int(time.time() * 1000)
        baton.index_sessions([{"id": "ses_1", "time": {
            "busy": 0, "idle": 0, "updated": now_ms - 60_000}}])
        # 取得から TTL を過ぎた索引は引けない（古い busy/updated で判定しない）。
        baton._SESSION_INDEX["by_id"]["ses_1"] = (
            time.time() - baton.SESSION_INDEX_TTL - 1,
            baton._SESSION_INDEX["by_id"]["ses_1"][1])
        self.assertIsNone(baton.indexed_session("ses_1"))
        self.assertFalse(baton.session_running_from_messages(
            "ses_1", set(), live_messages(), now_ms))


class SessionIndexTest(unittest.TestCase):
    def setUp(self):
        baton._SESSION_INDEX["by_id"].clear()

    def tearDown(self):
        baton._SESSION_INDEX["by_id"].clear()

    def test_fetch_all_sessions_populates_index(self):
        now_ms = int(time.time() * 1000)
        sessions = [{"id": "ses_1", "time": {"updated": now_ms - 1000}}]
        with mock.patch.object(baton, "oc_request",
                               lambda *a, **k: {"data": sessions}):
            baton.fetch_all_sessions({"limit": "50", "order": "desc"})
        self.assertEqual(baton.indexed_session("ses_1"), sessions[0])

    def test_index_expires_old_entries(self):
        baton.index_sessions([{"id": "ses_1", "time": {}}])
        sid, entry = next(iter(baton._SESSION_INDEX["by_id"].items()))
        baton._SESSION_INDEX["by_id"][sid] = (
            time.time() - baton.SESSION_INDEX_TTL - 1, entry[1])
        baton.index_sessions([{"id": "ses_2", "time": {}}])
        self.assertNotIn(sid, baton._SESSION_INDEX["by_id"])
        self.assertIn("ses_2", baton._SESSION_INDEX["by_id"])


class NowaitRefreshTest(unittest.TestCase):
    """一覧が slow-fetch で active を待たず直近の値を使うと、誰も取り直さなく
    なりキャッシュが凍って実行中の ▶ が消え続ける。nowait の呼び出しの合間に
    裏で取り直す。"""

    def setUp(self):
        baton.active_cache_invalidate()
        self.on = baton._ACTIVE_STORE["on"]
        baton._ACTIVE_STORE["on"] = False

    def tearDown(self):
        baton._ACTIVE_STORE["on"] = self.on
        baton.active_cache_invalidate()

    def stale_cache(self):
        baton._ACTIVE_CACHE.update(at=0.0, fn=baton.oc_request,
                                   ids=frozenset({"ses_old"}))

    def test_returns_ids_immediately(self):
        self.stale_cache()
        baton._ACTIVE_STORE["on"] = True
        with mock.patch.object(baton.threading, "Thread") as thread:
            ids = baton.active_session_ids_nowait()
        self.assertEqual(ids, frozenset({"ses_old"}))
        thread.assert_called()

    def test_no_thread_before_startup(self):
        # 起動前（active_state_load 前）は裏取り直しを走らせない（テスト等）。
        self.stale_cache()
        baton._ACTIVE_STORE["on"] = False
        with mock.patch.object(baton.threading, "Thread") as thread:
            baton.active_session_ids_nowait()
        thread.assert_not_called()

    def test_no_thread_when_cache_fresh(self):
        baton._ACTIVE_CACHE.update(at=time.time(), fn=baton.oc_request,
                                   ids=frozenset())
        baton._ACTIVE_STORE["on"] = True
        with mock.patch.object(baton.threading, "Thread") as thread:
            baton.active_session_ids_nowait()
        thread.assert_not_called()

    def test_refresh_runs_in_thread_target(self):
        self.stale_cache()
        baton._ACTIVE_STORE["on"] = True
        with mock.patch.object(baton.threading, "Thread") as thread:
            baton.active_session_ids_nowait()
        target = thread.call_args.kwargs.get("target") \
            or thread.call_args.args[0]
        self.assertEqual(target, baton.active_session_ids_refresh_async)
        with mock.patch.object(baton, "active_session_ids") as refresh:
            target()
        refresh.assert_called_once()

    def test_refresh_is_singleton(self):
        # 取り直し中はもう一つ走らせない（同時に1スレッドだけ）。
        with baton._ACTIVE_ASYNC_LOCK:
            with mock.patch.object(baton, "active_session_ids") as refresh:
                baton.active_session_ids_refresh_async()
        refresh.assert_not_called()

    def test_refresh_releases_lock(self):
        with mock.patch.object(baton, "active_session_ids"):
            baton.active_session_ids_refresh_async()
        self.assertFalse(baton._ACTIVE_ASYNC_LOCK.locked())


if __name__ == "__main__":
    unittest.main()
