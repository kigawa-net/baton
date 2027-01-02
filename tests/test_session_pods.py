"""セッション専用 pod（1セッション=1pod、v0.10.596）。

- 新規セッション（backend 指定なし）を専用 pod（s-<16進8桁>）へ作る
- 作れない環境では従来どおり backend_for_new の割り当て先へフォールバック
- baton.json の {"sessionPods": {"enabled": false}} / BATON_SESSION_PODS=0 で無効
- セッション削除時に持ち主一致の専用 pod を消す（deletePvc 既定 true）
- 作成直後は印 True、セッション作成後に持ち主の sessionID へ差し替える
"""
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_sp", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_sp", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw",
         "directories": ["/dev/proj-b"]},
    ],
}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.f.write_text(json.dumps(CFG), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.SESSION_BACKEND.clear()
        self.config = {}

        def fake_load_config():
            return dict(self.config)

        self.patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.f),
            mock.patch.object(baton, "load_config", side_effect=fake_load_config),
            mock.patch.object(baton, "coldstart_targets", return_value={}),
            # CI（kubectl の無いコンテナ）でも専用 pod 作成経路をテストできるようにする。
            mock.patch.object(baton.shutil, "which", return_value="/usr/bin/kubectl"),
            mock.patch.dict(baton.os.environ, {}, clear=False),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def raw(self):
        return json.loads(self.f.read_text(encoding="utf-8"))

    def entry(self, name):
        return next(b for b in self.raw()["backends"] if b["name"] == name)


class ConfigTest(Base):
    def test_enabled_by_default(self):
        self.assertTrue(baton.session_pods_enabled())
        self.assertTrue(baton.session_pods_delete_pvc())

    def test_disabled_by_config(self):
        self.config = {"sessionPods": {"enabled": False}}
        self.assertFalse(baton.session_pods_enabled())
        # deletePvc は別のスイッチ。
        self.assertTrue(baton.session_pods_delete_pvc())
        self.config = {"sessionPods": {"deletePvc": False}}
        self.assertTrue(baton.session_pods_enabled())
        self.assertFalse(baton.session_pods_delete_pvc())

    def test_disabled_by_env(self):
        baton.os.environ["BATON_SESSION_PODS"] = "0"
        self.assertFalse(baton.session_pods_enabled())
        baton.os.environ.pop("BATON_SESSION_PODS")


class NameTest(Base):
    def test_name_shape_and_uniqueness(self):
        cfg = {"order": ["main", "b"], "backends": {}, "default": "main"}
        name = baton.session_pod_name(cfg)
        self.assertRegex(name, re.compile(r"^s-[0-9a-f]{8}$"))
        self.assertNotIn(name, cfg["order"])

    def test_name_avoids_used(self):
        cfg = {"order": ["main", "s-00000000"], "backends": {}, "default": "main"}
        with mock.patch.object(baton.secrets, "token_hex",
                               side_effect=["00000000", "12345678"]):
            name = baton.session_pod_name(cfg)
        self.assertEqual(name, "s-12345678")


class EntryTest(Base):
    def test_validate_keeps_marker(self):
        out = baton._validate_backend_entry(
            {"name": "s-12345678", "url": "http://x:1", "sessionPod": "ses_a"})
        self.assertEqual(out["sessionPod"], "ses_a")
        out = baton._validate_backend_entry(
            {"name": "s-12345678", "url": "http://x:1", "sessionPod": True})
        self.assertIs(out["sessionPod"], True)
        self.assertNotIn("sessionPod",
                         baton._validate_backend_entry({"name": "b", "url": "http://x:1"}))

    def test_create_and_update_entry(self):
        baton.create_backend_entry({"name": "s-12345678", "url": "http://x:1",
                                    "sessionPod": True})
        self.assertTrue(self.entry("s-12345678").get("sessionPod"))
        baton.update_backend_entry("s-12345678", {"sessionPod": "ses_a"})
        self.assertEqual(self.entry("s-12345678").get("sessionPod"), "ses_a")
        baton.update_backend_entry("s-12345678", {"sessionPod": None})
        self.assertNotIn("sessionPod", self.entry("s-12345678"))


class CreateTest(Base):
    def setUp(self):
        super().setUp()
        self.calls = []
        kubectl = mock.patch.object(baton.shutil, "which", return_value="/usr/bin/kubectl")
        kubectl.start()
        self.addCleanup(kubectl.stop)

        def fake_pod_create(short, from_short=None, **kwargs):
            self.calls.append((short, from_short, kwargs))
            body = {"name": short, "url": f"http://{short}:1", "password": "pw"}
            if kwargs.get("session_pod"):
                body["sessionPod"] = True
            baton.create_backend_entry(body)
            return {"short": short, "warnings": []}

        pod_patch = mock.patch.object(baton, "pod_create", side_effect=fake_pod_create)
        self.patches.append(pod_patch)
        pod_patch.start()

    def test_disabled_uses_assignment(self):
        self.config = {"sessionPods": {"enabled": False}}
        cfg = baton.load_backends()
        name = baton.backend_for_new_session(cfg, "/dev/proj-b/x")
        self.assertEqual(name, "b")
        self.assertEqual(self.calls, [])

    def test_enabled_creates_dedicated_pod(self):
        cfg = baton.load_backends()
        name = baton.backend_for_new_session(cfg, "/dev/proj-b/x")
        self.assertRegex(name, re.compile(r"^s-[0-9a-f]{8}$"))
        self.assertEqual(len(self.calls), 1)
        short, source, kwargs = self.calls[0]
        self.assertEqual(short, name)
        self.assertEqual(source, "b")
        self.assertTrue(kwargs.get("session_pod"))
        self.assertEqual(kwargs.get("provider"), "k8s")
        self.assertTrue(kwargs.get("start"))
        # 呼び出し元の cfg も最新化される（直後に KeyError にならない）。
        self.assertIn(name, cfg["backends"])
        self.assertIn(name, cfg["order"])
        # backends.json に専用 pod の印付きで登録されている。
        self.assertTrue(self.entry(name).get("sessionPod"))

    def test_failure_falls_back_to_assignment(self):
        self.calls.append(None)
        self.patches[-1].stop()
        self.patches[-1] = mock.patch.object(
            baton, "pod_create",
            side_effect=baton.RelayError("kubectl がありません", 503))
        self.patches[-1].start()
        cfg = baton.load_backends()
        name = baton.backend_for_new_session(cfg, "/dev/proj-b/x")
        self.assertEqual(name, "b")

    def test_oc_request_creates_session_on_pod_and_marks_owner(self):
        calls = []

        def fake(conn, method, path, body=None, timeout=1):
            url = conn[0] if conn else "http://main"
            calls.append((url, method, path))
            if method == "POST" and path.startswith("/api/session"):
                return {"data": {"id": "ses_new1"}}
            return {"data": {}}

        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            baton.oc_request("POST", "/api/session",
                             {"location": {"directory": "/dev/proj-b"}})
        # セッション作成は新規専用 pod 宛て。
        self.assertTrue(calls[0][0].startswith("http://s-"))
        self.assertEqual(calls[0][1], "POST")
        short = calls[0][0].split("//", 1)[1].split(":")[0]
        # 持ち主の sessionID が印に差し替わっている。
        self.assertEqual(self.entry(short).get("sessionPod"), "ses_new1")
        self.assertEqual(baton.SESSION_BACKEND.get("ses_new1"), short)


class OwnerTest(Base):
    POD = "s-12345678"

    def setUp(self):
        super().setUp()
        raw = self.raw()
        raw["backends"].append({"name": self.POD, "url": "http://p:1",
                                "password": "pw", "sessionPod": "ses_a"})
        self.f.write_text(json.dumps(raw), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.SESSION_BACKEND.update({"ses_a": self.POD, "ses_x": "b"})

    def test_owner_requires_marker_match(self):
        self.assertEqual(baton.session_pod_owner("ses_a"), self.POD)
        # 印が無い・別のセッション・対応表が無い。
        self.assertIsNone(baton.session_pod_owner("ses_x"))
        self.assertIsNone(baton.session_pod_owner("ses_unknown"))

    def test_cleanup_deletes_pod_and_pvc(self):
        deleted = []

        def fake_delete(short, keep_pvc=True, unregister=True):
            deleted.append((short, keep_pvc))
            return {"short": short, "notes": ["ok"]}

        with mock.patch.object(baton, "pod_delete", side_effect=fake_delete):
            notes = baton.session_pod_cleanup("ses_a", self.POD)
        self.assertEqual(deleted, [(self.POD, False)])
        self.assertEqual(notes, ["ok"])

    def test_cleanup_keeps_pvc_when_configured(self):
        self.config = {"sessionPods": {"deletePvc": False}}
        deleted = []

        def fake_delete(short, keep_pvc=True, unregister=True):
            deleted.append((short, keep_pvc))
            return {"short": short, "notes": []}

        with mock.patch.object(baton, "pod_delete", side_effect=fake_delete):
            baton.session_pod_cleanup("ses_a", self.POD)
        self.assertEqual(deleted, [(self.POD, True)])

    def test_cleanup_skips_pod_with_other_sessions(self):
        mapping = {"ses_a": self.POD, "ses_b": self.POD}
        with mock.patch.object(baton, "session_backend_load", return_value=mapping), \
                mock.patch.object(baton, "pod_delete") as m:
            notes = baton.session_pod_cleanup("ses_a", self.POD)
        self.assertIsNone(notes)
        self.assertFalse(m.called)

    def test_cleanup_skips_non_owner(self):
        with mock.patch.object(baton, "pod_delete") as m:
            self.assertIsNone(baton.session_pod_cleanup("ses_a", "b"))
        self.assertFalse(m.called)


if __name__ == "__main__":
    unittest.main()
