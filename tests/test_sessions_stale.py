import importlib.machinery
import importlib.util
import unittest
from unittest import mock

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("baton_stale", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_stale", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


def cfg(name="main"):
    return {"order": [name], "default": name,
            "backends": {name: {"url": "http://x/" + name}}}


STALE = [{"id": "ses_old1", "title": "古い一覧", "time": {"updated": 1}}]


class SessionsStaleTest(unittest.TestCase):
    """上流が一時的に固まったとき、一覧を 500 にせずキャッシュで返す。

    2026-12-17 の本番アクセスログで、main backend（coldstart対象外）の応答が
    遅い時間帯に GET /sessions が 127〜158 秒後に 500 になった（3件）。
    一覧は UI の最初の画面なので、少し古くても見える方がいい。"""

    def patch_down(self, target=False):
        stack = [
            mock.patch.object(baton, "coldstart_asleep", lambda n: False),
            mock.patch.object(baton, "coldstart_is_target", lambda n: target),
            mock.patch.object(baton, "backend_conn", lambda b: b["url"]),
            mock.patch.object(baton, "_oc_request_to",
                              self._raise_down),
            mock.patch.object(baton, "session_cache_sessions",
                              lambda n, params=None: [dict(i) for i in STALE]),
            mock.patch.object(baton, "session_cache_put_sessions", lambda n, i: None),
            mock.patch.object(baton, "session_backend_note", lambda *a, **k: None),
            mock.patch.object(baton, "coldstart_targets", lambda: []),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)

    def _raise_down(self, conn, method, path, body=None, timeout=120):
        raise baton.RelayError("upstream hung", 503)

    def test_non_coldstart_backend_serves_cached_list(self):
        self.patch_down(target=False)
        out = baton._merge_session_lists(
            cfg(), "GET", "/api/session?limit=50&order=desc", None, 20)
        self.assertEqual([s["id"] for s in out["data"]], ["ses_old1"])
        # 応答しないだけで停止中ではないので、offline マークは付けない
        self.assertNotIn("offline", out["data"][0])

    def test_no_cache_still_raises(self):
        self.patch_down(target=False)
        stack = [mock.patch.object(baton, "session_cache_sessions",
                                   lambda n, params=None: [])]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(baton.RelayError):
            baton._merge_session_lists(
                cfg(), "GET", "/api/session?limit=50&order=desc", None, 20)

    def test_coldstart_backend_keeps_offline_mark(self):
        self.patch_down(target=True)
        out = baton._merge_session_lists(
            cfg(), "GET", "/api/session?limit=50&order=desc", None, 20)
        self.assertEqual([s["id"] for s in out["data"]], ["ses_old1"])
        self.assertIs(out["data"][0]["offline"], True)

    def test_paging_page_does_not_use_stale(self):
        # 2ページ目以降は混ぜると順序が壊れるので、従来どおりエラーになる
        self.patch_down(target=False)
        cursor = baton.json.dumps({"main": "tok"}, separators=(",", ":"))
        with self.assertRaises(baton.RelayError):
            baton._merge_session_lists(
                cfg(), "GET", "/api/session?limit=50&order=desc&cursor=" + cursor,
                None, 20)


if __name__ == "__main__":
    unittest.main()
