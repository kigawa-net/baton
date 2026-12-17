import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_pagingbudget", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_pagingbudget", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)
baton.ROUTING_PERSIST = False


def make_msg(mid):
    return {"id": mid, "text": "m" + mid}


class PagingBudgetTest(unittest.TestCase):
    """頁送りに合計予算を設け、上流停滞時に開きが数分固まるのを防ぐ
    （35秒・218秒の select開きの実測、2026-12-17/18）。"""

    def setUp(self):
        baton.MESSAGE_CACHE.clear()

    def test_budget_stops_paging_and_keeps_retry(self):
        # 予算0（即タイムアウト扱い）→ 先頭ページだけで打ち切り、cursor 頁は取りに行かない
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append(path)
            if "cursor=" in path:
                raise AssertionError("budget exceeded but paged")
            return {"data": [make_msg("m1"), make_msg("m2")],
                    "cursor": {"next": "tok"}}

        with mock.patch.object(baton, "MESSAGE_PAGING_BUDGET", 0.0), \
                mock.patch.object(baton, "oc_request", fake):
            out = baton.fetch_session_messages("ses_x", 100)
        self.assertEqual([m["id"] for m in out], ["m1", "m2"])
        self.assertEqual(len(calls), 1)  # 先頭ページのみ
        # full にしないので、次回の開きで全件取り直しを再試行する
        entry = baton.message_cache_get("ses_x")
        self.assertIsNotNone(entry)

    def test_normal_paging_still_walks_cursor(self):
        pages = {
            "": {"data": [make_msg("m1")], "cursor": {"next": "t1"}},
            "t1": {"data": [make_msg("m2")], "cursor": None},
        }

        def fake(method, path, body=None, timeout=120):
            if "cursor=" in path:
                return pages["t1"]
            return pages[""]

        with mock.patch.object(baton, "MESSAGE_PAGING_BUDGET", 15.0), \
                mock.patch.object(baton, "oc_request", fake):
            out = baton.fetch_session_messages("ses_y", 100)
        self.assertEqual([m["id"] for m in out], ["m1", "m2"])  # 新しい順（頁が後ろに付く）


class PagingBudgetWiringTest(unittest.TestCase):
    def test_budget_const_and_check(self):
        self.assertIn("MESSAGE_PAGING_BUDGET = 15.0", SOURCE)
        self.assertIn("if time.time() - paging_started > MESSAGE_PAGING_BUDGET:", SOURCE)


if __name__ == "__main__":
    unittest.main()
