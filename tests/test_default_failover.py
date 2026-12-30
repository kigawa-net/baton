"""既定接続先のフェイルオーバー: 単一の pod に依存しない（v0.10.433）。

- 既定の接続先が直近で繋がらないとき、url 付きの他の接続先へ寄せる
  （default_pick / oc_request の GET 代用 / backend_for_new の pod 選び）
- 死活は warm loop の _BACKEND_UP と、要求で接続できない 503 を見たときの
  短期の記憶（backend_mark_bad / backend_mark_ok）から分かる
"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_df", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_df", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw"},
        {"name": "c", "url": "http://c:1", "password": "pw"},
    ],
}

CFG_POD_DEFAULT = {
    "default": "b",
    "backends": [
        {"name": "b", "url": "http://b:1", "password": "pw"},
        {"name": "c", "url": "http://c:1", "password": "pw"},
    ],
}


class FailoverTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.f.write_text(json.dumps(CFG), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.SESSION_BACKEND.clear()
        baton._BACKEND_BAD.clear()
        baton._BACKEND_UP.clear()
        self.calls = []

        def fake(conn, method, path, body=None, timeout=1):
            url = conn[0] if conn else "http://main"
            self.calls.append((url, method, path))
            if url in self.dead:
                raise baton.RelayError("OpenCode に接続できません（%s）: down" % url, 503)
            if path == "/api/session" and method == "POST":
                return {"data": {"id": "ses_new_" + url[-1]}}
            if path.startswith("/api/session/ses"):
                if self.owner.get(path.split("/")[3]) != url:
                    raise baton.RelayError("nf", 404)
                return {"data": {}}
            return {"data": url}

        self.dead = set()      # 死んでいる接続先の url
        self.owner = {}        # session id -> backend url
        self.config = {}

        def fake_load_config():
            return dict(self.config)

        self.patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.f),
            mock.patch.object(baton, "_oc_request_to", side_effect=fake),
            mock.patch.object(baton, "read_service", return_value=("http://main", "u", "p")),
            mock.patch.object(baton, "load_config", side_effect=fake_load_config),
            mock.patch.object(baton, "coldstart_targets", return_value={}),
            # セッション専用 pod（既定有効）はこのファイルの対象外。環境変数で無効化する。
            mock.patch.dict(baton.os.environ, {"BATON_SESSION_PODS": "0"}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    # ---- backend_down / default_pick ----

    def test_unknown_backend_is_assumed_alive(self):
        self.assertFalse(baton.backend_down("b"))

    def test_mark_bad_then_ok(self):
        baton.backend_mark_bad("b")
        self.assertTrue(baton.backend_down("b"))
        baton.backend_mark_ok("b")
        self.assertFalse(baton.backend_down("b"))

    def test_warm_loop_down_is_respected(self):
        baton._BACKEND_UP["b"] = False
        self.assertTrue(baton.backend_down("b"))

    def test_default_pick_prefers_default(self):
        cfg = baton._backends_value_of(CFG)
        self.assertEqual(baton.default_pick(cfg), "main")

    def test_default_pick_skips_bad_default(self):
        cfg = baton._backends_value_of(CFG)
        baton.backend_mark_bad("main")
        self.assertEqual(baton.default_pick(cfg), "b")
        baton.backend_mark_bad("b")
        self.assertEqual(baton.default_pick(cfg), "c")

    def test_default_pick_pod_default(self):
        self.f.write_text(json.dumps(CFG_POD_DEFAULT), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        cfg = baton._backends_value_of(CFG_POD_DEFAULT)
        self.assertEqual(baton.default_pick(cfg), "b")
        baton.backend_mark_bad("b")
        self.assertEqual(baton.default_pick(cfg), "c")

    def test_default_pick_all_bad_returns_default(self):
        cfg = baton._backends_value_of(CFG)
        baton.backend_mark_bad("main")
        baton.backend_mark_bad("b")
        baton.backend_mark_bad("c")
        self.assertEqual(baton.default_pick(cfg), "main")

    # ---- oc_request ----

    def test_get_fails_over_to_next_pod(self):
        self.dead.add("http://main")
        out = baton.oc_request("GET", "/api/config")
        self.assertEqual(out["data"], "http://b:1")
        # 失敗は記憶され、次の要求は最初から pod へ行く。
        baton._BACKEND_BAD.clear()
        baton.backend_mark_bad("main")
        self.calls.clear()
        out = baton.oc_request("GET", "/api/config")
        self.assertEqual(out["data"], "http://b:1")

    def test_non_get_does_not_fail_over(self):
        self.dead.add("http://main")
        with self.assertRaises(baton.RelayError) as cm:
            baton.oc_request("POST", "/api/config", {"x": 1})
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual([c[0] for c in self.calls], ["http://main"])

    def test_session_path_does_not_fail_over(self):
        # セッションは持ち主に固定。持ち主が死んでいれば 503 のまま。
        self.owner["ses_x"] = "http://main"
        self.dead.add("http://main")
        with self.assertRaises(baton.RelayError) as cm:
            baton.oc_request("POST", "/api/session/ses_x/prompt", {})
        self.assertEqual(cm.exception.status, 503)

    # ---- backend_for_new ----

    def test_new_session_skips_bad_pod(self):
        baton.backend_mark_bad("b")
        baton.oc_request("POST", "/api/session", {})
        self.assertEqual(self.calls[0][0], "http://c:1")

    def test_new_session_all_bad_falls_to_first_pod(self):
        baton.backend_mark_bad("b")
        baton.backend_mark_bad("c")
        baton.oc_request("POST", "/api/session", {})
        self.assertEqual(self.calls[0][0], "http://b:1")


if __name__ == "__main__":
    unittest.main()
