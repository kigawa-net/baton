"""プロジェクトのpodをGUIから指定する: backends CRUD + 割り当て。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_pod", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_pod", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class BackendCrudTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.patch = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.patch.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        self.patch.stop()
        self.d.cleanup()

    def test_create_update_delete(self):
        baton.create_backend_entry({"name": "main"})
        baton.create_backend_entry({"name": "pod-b", "url": "http://b:1",
                                    "directories": ["/proj"]})
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        self.assertEqual(raw["default"], "main")
        # 重複は拒否
        with self.assertRaises(baton.RelayError):
            baton.create_backend_entry({"name": "pod-b"})
        # 既定変更
        baton.set_default_backend("pod-b")
        self.assertEqual(json.loads(self.f.read_text(encoding="utf-8"))["default"], "pod-b")
        # 更新（URLとdirectories置換）
        baton.update_backend_entry("pod-b", {"url": "http://b:2",
                                             "directories": ["/a", "/a/", "/b"]})
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        pod = next(b for b in raw["backends"] if b["name"] == "pod-b")
        self.assertEqual(pod["url"], "http://b:2")
        self.assertEqual(pod["directories"], ["/a", "/b"])
        # リネーム
        baton.update_backend_entry("pod-b", {"newName": "pod-c"})
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        self.assertIn("pod-c", [b["name"] for b in raw["backends"]])
        self.assertEqual(raw["default"], "pod-c")
        # 削除
        baton.delete_backend_entry("pod-c")
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        self.assertEqual([b["name"] for b in raw["backends"]], ["main"])

    def test_assign_moves_directory(self):
        baton.create_backend_entry({"name": "main"})
        baton.create_backend_entry({"name": "a", "url": "http://a",
                                    "directories": ["/proj"]})
        baton.create_backend_entry({"name": "b", "url": "http://b"})
        baton.assign_directory_backend("/proj", "b")
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        by_name = {x["name"]: x for x in raw["backends"]}
        self.assertNotIn("directories", by_name["a"])
        self.assertEqual(by_name["b"]["directories"], ["/proj"])
        # 空で自動に戻す
        baton.assign_directory_backend("/proj", "")
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        by_name = {x["name"]: x for x in raw["backends"]}
        self.assertNotIn("directories", by_name.get("b", {}))
        # 不正は拒否
        with self.assertRaises(baton.RelayError):
            baton.assign_directory_backend("relative", "b")
        with self.assertRaises(baton.RelayError):
            baton.assign_directory_backend("/proj", "nope")

    def test_backends_status_has_editable_fields(self):
        self.f.write_text(json.dumps({"default": "main", "backends": [
            {"name": "main"}, {"name": "b", "url": "http://b",
                               "password_file": "/tmp/pw",
                               "directories": ["/proj"]}]}), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        with mock.patch.object(baton, "_oc_request_to", side_effect=baton.RelayError("down", 503)):
            out = baton.backends_status()
        by_name = {b["name"]: b for b in out["backends"]}
        self.assertEqual(by_name["b"]["configUrl"], "http://b")
        self.assertEqual(by_name["b"]["passwordFile"], "/tmp/pw")
        self.assertIn("managed", out)


class BackendGuiWiringTest(unittest.TestCase):
    def test_gui_elements(self):
        for needle in [
            'id="new-backend"',
            'id="cfg-newproject-backend"',
            'id="cfg-backend-new-name"',
            'id="cfg-backend-create"',
            "function backendForDirectory(",
            "function refreshBackends(",
            "function assignProjectBackend(",
            "function syncNewBackendOptions(",
            "function createBackendFromPanel(",
            "/backends/assign",
            'PATCH", body: JSON.stringify({default:',
            '"/backends/" + encodeURIComponent(b.name)',
        ]:
            self.assertIn(needle, SOURCE, needle)
        # 新規セッション・新規プロジェクトで backend を送る
        self.assertIn("body.backend = backend", SOURCE)
        self.assertIn("if (backend) body.backend = backend", SOURCE)


if __name__ == "__main__":
    unittest.main()
