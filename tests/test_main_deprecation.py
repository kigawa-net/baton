"""main backend（url 無し = ホスト直結）の段階的廃止: 新規セッションの pod 寄せ。

- 新規セッションの振り先が url 無し接続先（main）のとき、pod（url 付き）が
  あれば最初の pod へ寄せられる（v0.10.419）
- directories への明示的な割り当ては尊重する。pod が無い構成は従来どおり main
- baton.json の {"mainDeprecation": {"newSessionsToPods": false}} で従来動作に戻せる
- GET /backends は url 無し接続先に deprecated: true を付け、
  newSessionsToPods を返す
"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_md", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_md", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw",
         "directories": ["/dev/proj-b"]},
        {"name": "c", "url": "http://c:1", "password": "pw",
         "directories": ["/dev/proj-b/sub"]},
    ],
}

MAIN_ONLY = {"default": "main", "backends": [{"name": "main"}]}

MAINLESS = {
    "default": "b",
    "backends": [
        {"name": "b", "url": "http://b:1", "password": "pw"},
        {"name": "c", "url": "http://c:1", "password": "pw"},
    ],
}


class MainDeprecationTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.f.write_text(json.dumps(CFG), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.SESSION_BACKEND.clear()
        self.calls = []

        def fake(conn, method, path, body=None, timeout=1):
            url = conn[0] if conn else "http://main"
            self.calls.append((url, method, path))
            base, _, _ = path.partition("?")
            if base == "/api/session" and method == "POST":
                return {"data": {"id": "ses_new_" + url[-1]}}
            if base == "/api/session/active":
                return {"data": {}}
            if base == "/api/session" and method == "GET":
                return {"data": []}
            return {"data": url}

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

    def _post(self, body=None):
        return baton.oc_request("POST", "/api/session", body or {})

    def test_new_session_without_directory_goes_to_first_pod(self):
        self._post()
        self.assertEqual(self.calls[0][0], "http://b:1")

    def test_new_session_directory_match_unchanged(self):
        self._post({"location": {"directory": "/dev/proj-b/x"}})
        self.assertEqual(self.calls[0][0], "http://b:1")
        self.calls.clear()
        self._post({"location": {"directory": "/dev/proj-b/sub/y"}})
        self.assertEqual(self.calls[0][0], "http://c:1")

    def test_new_session_explicit_main_assignment_respected(self):
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        raw["backends"][0]["directories"] = ["/dev/host-proj"]
        self.f.write_text(json.dumps(raw), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        self._post({"location": {"directory": "/dev/host-proj/x"}})
        self.assertEqual(self.calls[0][0], "http://main")

    def test_only_main_stays_main(self):
        self.f.write_text(json.dumps(MAIN_ONLY), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        self._post()
        self.assertEqual(self.calls[0][0], "http://main")

    def test_knob_off_restores_main(self):
        self.config = {"mainDeprecation": {"newSessionsToPods": False}}
        self._post()
        self.assertEqual(self.calls[0][0], "http://main")

    def test_hint_backend_main_still_allowed(self):
        self._post({"backend": "main"})
        self.assertEqual(self.calls[0][0], "http://main")

    def test_mainless_config_routes_to_default_pod(self):
        self.f.write_text(json.dumps(MAINLESS), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        self._post()
        self.assertEqual(self.calls[0][0], "http://b:1")

    def test_backends_status_marks_host_entries_deprecated(self):
        status = baton.backends_status()
        by_name = {b["name"]: b for b in status["backends"]}
        self.assertTrue(by_name["main"]["deprecated"])
        self.assertFalse(by_name["b"]["deprecated"])
        self.assertTrue(status["newSessionsToPods"])

    def test_backends_status_reports_knob(self):
        self.config = {"mainDeprecation": {"newSessionsToPods": False}}
        status = baton.backends_status()
        self.assertFalse(status["newSessionsToPods"])

    def test_unit_backend_for_new(self):
        cfg = baton._backends_value_of(CFG)
        self.assertEqual(baton.backend_for_new(cfg, ""), "b")
        self.assertEqual(baton.backend_for_new(cfg, "/dev/proj-b"), "b")
        self.assertEqual(baton.backend_for_new(cfg, "/dev/other"), "b")
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        raw["backends"][0]["directories"] = ["/dev/host-proj"]
        cfg = baton._backends_value_of(raw)
        self.assertEqual(baton.backend_for_new(cfg, "/dev/host-proj"), "main")
        cfg = baton._backends_value_of(MAIN_ONLY)
        self.assertEqual(baton.backend_for_new(cfg, ""), "main")


class MainDeprecationUiTest(unittest.TestCase):
    """UI 側の非推奨表示とサーバーと同じ振り先計算が入っていること。"""

    def test_ui_has_deprecated_labels_and_mirror(self):
        html = baton.INDEX_HTML
        self.assertIn("backendForNew(", html)
        self.assertIn("（このホスト・非推奨）", html)
        self.assertIn("newSessionsToPods", html)

    def test_server_marks_deprecated_and_knob(self):
        src = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn("backend_for_new", src)
        self.assertIn("new_sessions_to_pods_enabled", src)


class MigrateMainTest(MainDeprecationTest):
    """POST /backends/migrate-main: main の役割を pod へ移す。"""

    def _names(self):
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        return raw, [b.get("name") for b in raw["backends"]]

    def test_migrate_moves_dirs_and_default(self):
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        raw["backends"][0]["directories"] = ["/dev/host-proj", "/dev/shared"]
        self.f.write_text(json.dumps(raw), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        res = baton.migrate_main_backend("b")
        self.assertEqual(res["moved"], ["/dev/host-proj", "/dev/shared"])
        self.assertEqual(res["default"], "b")
        self.assertFalse(res["removed"])
        raw, names = self._names()
        self.assertIn("main", names)
        self.assertEqual(raw["default"], "b")
        by = {b.get("name"): b for b in raw["backends"]}
        self.assertEqual(by["b"]["directories"], ["/dev/proj-b", "/dev/host-proj", "/dev/shared"])
        self.assertNotIn("directories", by["main"])

    def test_migrate_keep_default(self):
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        raw["backends"][0]["directories"] = ["/dev/host-proj"]
        self.f.write_text(json.dumps(raw), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        res = baton.migrate_main_backend("b", make_default=False)
        self.assertEqual(res["default"], "main")
        raw, _ = self._names()
        self.assertEqual(raw["default"], "main")

    def test_migrate_remove_main_cleans_session_map(self):
        baton.SESSION_BACKEND["ses_host"] = "main"
        res = baton.migrate_main_backend("b", remove_main=True)
        self.assertTrue(res["removed"])
        _, names = self._names()
        self.assertNotIn("main", names)
        self.assertNotIn("ses_host", baton.SESSION_BACKEND)
        # 削除後の default は残った最初の接続先（delete_backend_entry の規則）。
        raw, _ = self._names()
        self.assertEqual(raw["default"], "b")

    def test_migrate_rejects_main_as_target(self):
        with self.assertRaises(baton.RelayError) as cm:
            baton.migrate_main_backend("main")
        self.assertEqual(cm.exception.status, 400)

    def test_migrate_rejects_unknown_target(self):
        with self.assertRaises(baton.RelayError) as cm:
            baton.migrate_main_backend("zzz")
        self.assertEqual(cm.exception.status, 404)

    def test_migrate_requires_backends_file(self):
        self.f.unlink()
        baton._BACKENDS_CACHE.update(key=None, value=None)
        with self.assertRaises(baton.RelayError) as cm:
            baton.migrate_main_backend("b")
        self.assertEqual(cm.exception.status, 404)

    def test_migrate_already_done(self):
        self.f.write_text(json.dumps(MAINLESS), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        with self.assertRaises(baton.RelayError) as cm:
            baton.migrate_main_backend("c")
        self.assertEqual(cm.exception.status, 404)

    def test_ui_has_migrate_form(self):
        self.assertIn("/backends/migrate-main", baton.INDEX_HTML)
        self.assertIn("main から pod へ移行", baton.INDEX_HTML)


class NoMainBootstrapTest(unittest.TestCase):
    """backends.json が無い状態で割り当てると、main を入れずに作る（v0.10.422）。"""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        baton._BACKENDS_CACHE.update(key=None, value=None)
        self.patches = [mock.patch.object(baton, "BACKENDS_FILE", self.f)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def test_empty_assign_without_file_creates_nothing(self):
        self.assertIsNone(baton.assign_directory_backend("/proj", ""))
        self.assertFalse(self.f.exists())

    def test_first_assignment_creates_pod_default_without_main(self):
        baton.assign_directory_backend("/proj", "x")
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        self.assertEqual(raw["default"], "x")
        self.assertEqual([b["name"] for b in raw["backends"]], ["x"])
        self.assertEqual(raw["backends"][0]["directories"], ["/proj"])
        self.assertNotIn("main", [b["name"] for b in raw["backends"]])


if __name__ == "__main__":
    unittest.main()
