import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_sessionbudget", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_sessionbudget", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}


def make_session(sid):
    return {"id": sid, "time": {"busy": 0, "idle": 0, "updated": 0},
            "location": {}, "archived": False}


class SessionBudgetTest(unittest.TestCase):
    """一覧の頁送りにも合計予算を設ける（35秒の開きの実測、2026-12-18）。
    partial で返す。一覧は次のポーリングで取り直すので印は不要。"""

    def handler(self):
        handler = object.__new__(baton.Handler)
        import types
        handler.server = types.SimpleNamespace(directory="/tmp")
        return handler

    def setUp(self):
        baton.active_cache_invalidate()

    def test_budget_stops_session_paging(self):
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append(path)
            if "cursor=" in path:
                raise AssertionError("budget exceeded but paged")
            return {"data": [make_session("ses_1")],
                    "cursor": {"next": "tok"}}

        with mock.patch.object(baton, "SESSION_PAGING_BUDGET", 0.0), \
                mock.patch.object(baton, "oc_request", fake), \
                mock.patch.object(baton, "load_schedules", return_value=[]), \
                mock.patch.object(baton, "session_has_finished", lambda s: True):
            out = self.handler().list_sessions({})
        self.assertEqual([x["id"] for x in out["sessions"]], ["ses_1"])
        # cursor 頁は取りに行かない（/api/session/active 等の別呼び出しは除く）
        self.assertEqual([p for p in calls if "cursor=" in p], [])

    def test_slow_fetch_skips_active_wait(self):
        # 一覧の取得が遅い（上流停滞の兆候）ときは active（最長10秒）を待たない。
        with mock.patch.object(baton, "SESSIONS_SLOW_FETCH_SECONDS", 0.0), \
                mock.patch.object(baton, "fetch_all_sessions",
                                  return_value=[make_session("ses_1")]), \
                mock.patch.object(baton, "active_session_ids",
                                  side_effect=AssertionError("active を待つ")), \
                mock.patch.object(baton, "load_schedules", return_value=[]), \
                mock.patch.object(baton, "session_has_finished", lambda s: True):
            out = self.handler().list_sessions({})
        self.assertEqual([x["id"] for x in out["sessions"]], ["ses_1"])
        self.assertFalse(out["sessions"][0]["active"])

    def test_live_work_probe_stops_at_budget(self):
        # セッションごとの検査（上流への往復）は合計予算で打ち切る
        # （直列だと件数×待ちで /sessions が 94 秒になった実測の対策）。
        baton._SESSIONS_CACHE.update(at=0.0, key=None, value=None)
        now_ms = int(__import__("time").time() * 1000)
        sessions = []
        for i in range(1, 4):
            item = make_session(f"ses_{i}")
            item["time"]["updated"] = now_ms
            sessions.append(item)
        probed = []

        def rec_live(sid):
            probed.append(sid)
            return False

        def fake(method, path, body=None, timeout=120):
            return {"data": sessions, "cursor": {}}

        common = [
            mock.patch.object(baton, "oc_request", fake),
            mock.patch.object(baton, "load_schedules", return_value=[]),
            mock.patch.object(baton, "session_has_finished", lambda s: False),
            mock.patch.object(baton, "session_has_live_work", rec_live),
            mock.patch.object(baton, "scan_processes", lambda exclude_pids=None: []),
            mock.patch.object(baton, "opencode_server_pid", lambda: 0),
            mock.patch.object(baton, "session_live_owners", lambda *a, **k: set()),
            mock.patch.object(baton, "active_session_ids", return_value=frozenset()),
        ]
        for patcher in common:
            patcher.start()
            self.addCleanup(patcher.stop)
        # 予算 0 なら1件も見ない
        with mock.patch.object(baton, "SESSION_LIVE_WORK_BUDGET", 0.0):
            self.handler().list_sessions({})
        self.assertEqual(probed, [])
        # 予算が十分なら全部見る
        with mock.patch.object(baton, "SESSION_LIVE_WORK_BUDGET", 60.0):
            self.handler().list_sessions({})
        self.assertEqual(probed, ["ses_1", "ses_2", "ses_3"])

    def test_wiring(self):
        self.assertIn("SESSION_PAGING_BUDGET = 15.0", SOURCE)
        # 頁送りは fetch_all_sessions にまとまっている（一覧と修復の共通経路）。
        self.assertEqual(SOURCE.count("if time.time() - paging_started > SESSION_PAGING_BUDGET:"), 1)
        # 一覧の実行中検査には合計予算と短い待ちが効く。
        self.assertIn("SESSION_LIVE_WORK_BUDGET", SOURCE)
        self.assertIn("time.time() < live_work_deadline", SOURCE)


if __name__ == "__main__":
    unittest.main()
