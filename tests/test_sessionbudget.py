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

    def test_wiring(self):
        self.assertIn("SESSION_PAGING_BUDGET = 15.0", SOURCE)
        # 頁送りは fetch_all_sessions にまとまっている（一覧と修復の共通経路）。
        self.assertEqual(SOURCE.count("if time.time() - paging_started > SESSION_PAGING_BUDGET:"), 1)


if __name__ == "__main__":
    unittest.main()
