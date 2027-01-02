"""Coder backend: ワークスペース操作・backend 登録・Pod 機能の Coder 版。"""
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_coder", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_coder", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SETTINGS = {"url": "https://coder.example.com", "token": "tok", "tokenFile": "",
            "user": "kigawa", "template": "kubernetes", "app": "opencode",
            "passwordParameter": "opencode-password", "parameters": {}}


def make_ws(name="kodel", transition="start", status="succeeded",
            owner="kigawa", slug="opencode"):
    build = {"transition": transition, "status": status,
             "template_version_id": "tv-1"}
    if slug:
        build["resources"] = [{
            "agents": [{"apps": [{"slug": slug, "subdomain": False}]}]}]
    return {"id": "ws-id-1", "name": name, "owner_name": owner,
            "template_active_version_id": "tv-1", "latest_build": build}


class WorkspaceNameTest(unittest.TestCase):
    def test_normalizes_backend_name(self):
        self.assertEqual(baton.coder_workspace_name("Baton_Docs"),
                         "baton-docs")
        self.assertEqual(baton.coder_workspace_name("kodel"), "kodel")

    def test_leading_symbol_and_length(self):
        self.assertTrue(baton.coder_workspace_name("-x")[0].isalnum())
        self.assertLessEqual(len(baton.coder_workspace_name("a" * 60)), 32)

    def test_workspace_regex(self):
        self.assertTrue(baton.CODER_WORKSPACE_RE.match("kodel"))
        self.assertFalse(baton.CODER_WORKSPACE_RE.match("Kodel"))
        self.assertFalse(baton.CODER_WORKSPACE_RE.match("-kodel"))


class BackendEntryTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.patch = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.patch.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        self.patch.stop()
        self.d.cleanup()

    def test_create_keeps_coder_block(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://coder.example.com/@kigawa/kodel/apps/opencode",
            "password_file": "/tmp/pw", "directories": ["/home/kigawa/dev/x"],
            "coder": {"workspace": "kodel", "url": "https://coder.example.com",
                      "user": "kigawa", "app": "opencode"}})
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        entry = raw["backends"][0]
        self.assertEqual(entry["coder"]["workspace"], "kodel")
        self.assertEqual(entry["coder"]["app"], "opencode")
        self.assertEqual(baton.pod_provider("kodel"), "coder")
        self.assertEqual(baton.pod_provider("other"), "k8s")

    def test_update_replaces_block_and_can_clear(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://a/x", "coder": {"workspace": "kodel"}})
        baton.update_backend_entry("kodel", {"url": "https://a/y"})
        self.assertEqual(baton.coder_backend_block("kodel")["workspace"], "kodel")
        baton.update_backend_entry("kodel", {"coder": None})
        self.assertIsNone(baton.coder_backend_block("kodel"))
        self.assertEqual(baton.pod_provider("kodel"), "k8s")

    def test_invalid_workspace_rejected(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.create_backend_entry({"name": "x", "coder": {"workspace": "Bad Name"}})
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("coder.workspace", str(ctx.exception))

    def test_non_object_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.create_backend_entry({"name": "x", "coder": "kodel"})
        with self.assertRaises(baton.RelayError):
            baton.create_backend_entry({"name": "x", "coder": {}})

    def test_pod_provider_without_backends(self):
        self.assertEqual(baton.pod_provider("kodel"), "k8s")


class AppUrlTest(unittest.TestCase):
    def test_path_app(self):
        url = baton.coder_app_url(make_ws(), SETTINGS, "kodel")
        self.assertEqual(url,
                         "https://coder.example.com/@kigawa/kodel/apps/opencode")

    def test_subdomain_app(self):
        ws = make_ws()
        ws["latest_build"]["resources"][0]["agents"][0]["apps"][0].update(
            {"subdomain": True, "subdomain_name": "kodel-code"})
        url = baton.coder_app_url(ws, SETTINGS, "kodel")
        self.assertEqual(url, "https://kodel-code.coder.example.com/")

    def test_missing_app(self):
        self.assertIsNone(baton.coder_app_url(make_ws(slug=None), SETTINGS, "kodel"))


class StateTest(unittest.TestCase):
    def test_states(self):
        self.assertEqual(baton.coder_workspace_state(None), "missing")
        self.assertEqual(baton.coder_workspace_state(
            make_ws(transition="start", status="succeeded")), "running")
        self.assertEqual(baton.coder_workspace_state(
            make_ws(transition="start", status="pending")), "starting")
        self.assertEqual(baton.coder_workspace_state(
            make_ws(transition="stop", status="succeeded")), "stopped")
        self.assertEqual(baton.coder_workspace_state(
            make_ws(transition="delete", status="succeeded")), "deleting")
        self.assertEqual(baton.coder_workspace_state(
            make_ws(transition="start", status="failed")), "failed")
        self.assertFalse(baton.coder_workspace_running(
            make_ws(transition="stop", status="succeeded")))
        self.assertTrue(baton.coder_workspace_running(
            make_ws(transition="start", status="succeeded")))

    def test_job_status_wins_over_build_status(self):
        # build.status はワークスペース側の見かけ（running 等）も混ざる。
        # 完了判定は provisioner job.status（succeeded）で行う。
        ws = make_ws(transition="start", status="running")
        ws["latest_build"]["job"] = {"status": "succeeded", "error": ""}
        self.assertEqual(baton.coder_workspace_state(ws), "running")
        ws["latest_build"]["job"] = {"status": "failed", "error": "boom"}
        self.assertEqual(baton.coder_workspace_state(ws), "failed")


class CreateTest(unittest.TestCase):
    def test_create_posts_template_and_password(self):
        created = make_ws(name="docs")
        seen = {}

        def fake_api(method, path, body=None, **kw):
            seen.update(method=method, path=path, body=body)
            return created

        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_workspaces", return_value={}), \
                mock.patch.object(baton, "coder_template_id", return_value="tpl-1"), \
                mock.patch.object(baton, "coder_api", side_effect=fake_api), \
                mock.patch.object(baton, "_coder_wait", return_value=created):
            ws = baton.coder_workspace_create("docs", password="pw-value")
        self.assertEqual(ws["name"], "docs")
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["path"], "/api/v2/users/me/workspaces")
        self.assertEqual(seen["body"]["name"], "docs")
        self.assertEqual(seen["body"]["template_id"], "tpl-1")
        params = {p["name"]: p["value"] for p in seen["body"]["rich_parameter_values"]}
        self.assertEqual(params["opencode-password"], "pw-value")

    def test_create_requires_template(self):
        with mock.patch.object(baton, "coder_settings",
                               return_value=dict(SETTINGS, template="")):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_workspace_create("docs")
        self.assertEqual(ctx.exception.status, 400)

    def test_create_rejects_duplicate(self):
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"docs": make_ws(name="docs")}):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_workspace_create("docs")
        self.assertEqual(ctx.exception.status, 409)


class TransitionTest(unittest.TestCase):
    def test_start_when_stopped_posts_build(self):
        stopped = make_ws(transition="stop", status="succeeded")
        calls = []

        def fake_api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if method == "POST":
                return {"id": "build-1"}
            return stopped

        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"kodel": stopped}), \
                mock.patch.object(baton, "coder_api", side_effect=fake_api), \
                mock.patch.object(baton, "_coder_wait", return_value=stopped):
            baton.coder_workspace_transition("kodel", "start", wait_s=10)
        post = [c for c in calls if c[0] == "POST"]
        self.assertEqual(post[0][1], "/api/v2/workspaces/ws-id-1/builds")
        self.assertEqual(post[0][2]["transition"], "start")
        self.assertEqual(post[0][2]["template_version_id"], "tv-1")

    def test_start_when_running_is_noop(self):
        running = make_ws(transition="start", status="succeeded")
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"kodel": running}), \
                mock.patch.object(baton, "coder_api") as api:
            result = baton.coder_workspace_transition("kodel", "start", wait_s=10)
        api.assert_not_called()
        self.assertEqual(result["name"], "kodel")

    def test_missing_workspace_is_404(self):
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_workspaces", return_value={}):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_workspace_transition("kodel", "stop")
        self.assertEqual(ctx.exception.status, 404)

    def test_delete_wait_treats_gone_as_done(self):
        # 削除完了は 410 Gone → None（gone_ok のときだけ。build 中の消失はエラー）。
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_api", return_value=None):
            self.assertIsNone(baton._coder_wait("ws-1", 5, SETTINGS, "削除",
                                               gone_ok=True))
            with self.assertRaises(baton.RelayError):
                baton._coder_wait("ws-1", 5, SETTINGS, "build")

    def test_delete_passes_gone_ok(self):
        ws = make_ws(name="kodel")
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"kodel": ws}), \
                mock.patch.object(baton, "coder_api", return_value={"id": "b1"}), \
                mock.patch.object(baton, "coder_workspaces_invalidate"), \
                mock.patch.object(baton, "_coder_wait") as wait:
            baton.coder_workspace_delete("kodel", wait_s=10)
        self.assertEqual(wait.call_args.kwargs.get("gone_ok"), True)


class PodLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.d.name)
        self.f = base / "backends.json"
        self.patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.f),
            mock.patch.object(baton, "POD_PASSWORD_BASE", base / "pods"),
            mock.patch.object(baton, "coder_settings", return_value=SETTINGS),
        ]
        for p in self.patches:
            p.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.PODS_CACHE.update(at=0.0, data=None)
        baton.coder_workspaces_invalidate()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.d.cleanup()

    def _register(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://coder.example.com/@kigawa/kodel/apps/opencode",
            "password_file": str(pathlib.Path(self.d.name) / "pw"),
            "coder": {"workspace": "kodel", "url": "https://coder.example.com",
                      "user": "kigawa", "app": "opencode"}})

    def test_pod_create_coder_registers_backend(self):
        ws = make_ws(name="kodel")
        with mock.patch.object(baton, "coder_workspace_create",
                               return_value=ws) as create, \
                mock.patch.object(baton, "_coder_prepare_workspace",
                                  return_value=[]) as prepare, \
                mock.patch.object(baton, "pods_invalidate"):
            res = baton.pod_create("kodel", provider="coder")
        create.assert_called_once()
        prepare.assert_called_once()
        self.assertEqual(res["provider"], "coder")
        self.assertEqual(res["url"],
                         "https://coder.example.com/@kigawa/kodel/apps/opencode")
        entry = json.loads(self.f.read_text(encoding="utf-8"))["backends"][0]
        self.assertEqual(entry["coder"]["workspace"], "kodel")
        self.assertTrue(entry["password_file"].endswith("/pods/kodel/opencode/pod.password"))
        self.assertEqual(baton.pod_provider("kodel"), "coder")

    def test_prepare_workspace_retries_seed_until_ssh_ready(self):
        seed = mock.Mock(side_effect=[
            baton.RelayError("ssh not ready", 502), [],
        ])
        ssh = mock.Mock(return_value="")
        with mock.patch.object(baton, "coder_start_opencode"), \
                mock.patch.object(baton, "coder_seed", seed), \
                mock.patch.object(baton, "_coder_ssh_run", ssh), \
                mock.patch.object(baton.time, "sleep") as sleep:
            warnings = baton._coder_prepare_workspace(
                "s-abcdef12", wait_s=10)
        self.assertEqual(warnings, [])
        self.assertEqual(seed.call_count, 2)
        self.assertEqual(ssh.call_count, 1)
        self.assertEqual(sleep.call_count, 1)

    def test_prepare_workspace_waits_for_opencode(self):
        ssh = mock.Mock(side_effect=[
            baton.RelayError("OpenCode 未起動", 502), "",
        ])
        with mock.patch.object(baton, "coder_start_opencode"), \
                mock.patch.object(baton, "coder_seed", return_value=[]) as seed, \
                mock.patch.object(baton, "_coder_ssh_run", ssh), \
                mock.patch.object(baton.time, "sleep") as sleep:
            warnings = baton._coder_prepare_workspace(
                "s-abcdef12", wait_s=10)
        self.assertEqual(warnings, [])
        self.assertEqual(seed.call_count, 1)
        self.assertEqual(ssh.call_count, 2)
        self.assertEqual(sleep.call_count, 1)

    def test_prepare_workspace_zero_wait_tries_once(self):
        with mock.patch.object(baton, "coder_start_opencode"), \
                mock.patch.object(baton, "coder_seed",
                               side_effect=baton.RelayError("failed", 502)) as seed, \
                mock.patch.object(baton.time, "sleep") as sleep:
            with self.assertRaises(baton.RelayError):
                baton._coder_prepare_workspace("s-abcdef12", wait_s=0)
        self.assertEqual(seed.call_count, 1)
        sleep.assert_not_called()

    def test_pod_create_coder_without_template_setting_fails(self):
        with mock.patch.object(baton, "coder_settings",
                               return_value=dict(SETTINGS, template="")):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.pod_create("kodel", provider="coder")
        self.assertEqual(ctx.exception.status, 400)

    def test_pod_create_default_provider_is_k8s_without_coder(self):
        with mock.patch.object(baton, "coder_configured", return_value=False), \
                mock.patch.object(baton, "kubectl_get", return_value=None), \
                mock.patch.object(baton, "_pod_build_manifests",
                                  return_value=({}, {"kind": "Service"}, [], "x")), \
                mock.patch.object(baton, "_pod_create_pvcs", return_value=([], [])), \
                mock.patch.object(baton, "ensure_service_account",
                                  side_effect=lambda d: d), \
                mock.patch.object(baton, "kubectl_apply", return_value="ok"), \
                mock.patch.object(baton, "kubectl_scale", return_value="scaled"), \
                mock.patch.object(baton, "pod_seed", return_value=[]), \
                mock.patch.object(baton, "_pod_register_backend", return_value=None), \
                mock.patch.object(baton, "ensure_pod_password", return_value="pw"), \
                mock.patch.object(baton, "pods_invalidate"):
            res = baton.pod_create("docs", wait_ready_s=0, wait_password_s=0)
        self.assertNotEqual(res.get("provider"), "coder")

    def test_delete_coder_removes_workspace_and_registration(self):
        self._register()
        with mock.patch.object(baton, "coder_workspace_of",
                               return_value=make_ws(name="kodel")), \
                mock.patch.object(baton, "coder_workspace_delete") as delete, \
                mock.patch.object(baton, "pods_invalidate"):
            res = baton.pod_delete("kodel")
        delete.assert_called_once_with("kodel")
        self.assertIsNone(baton.coder_backend_block("kodel"))
        self.assertEqual(res["provider"], "coder")
        raw = baton.read_backends_raw() or {}
        self.assertNotIn("kodel", [b.get("name") for b in raw.get("backends") or []])

    def test_delete_coder_404_when_nothing_exists(self):
        with mock.patch.object(baton, "coder_workspace_of", return_value=None):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.pod_delete_coder("kodel")
        self.assertEqual(ctx.exception.status, 404)

    def test_set_running_start_and_stop(self):
        self._register()
        stopped = make_ws(name="kodel", transition="stop")
        running = make_ws(name="kodel")
        with mock.patch.object(baton, "coder_workspace_of",
                               side_effect=[stopped, stopped, running]), \
                mock.patch.object(baton, "coder_workspace_transition") as trans, \
                mock.patch.object(baton, "coder_workspaces_invalidate"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "coldstart_note"), \
                mock.patch.object(baton, "coldstart_mark"):
            res = baton.pod_set_running("kodel", True)
        trans.assert_called_once_with("kodel", "start", wait_s=0)
        self.assertEqual(res["provider"], "coder")
        self.assertTrue(res["running"])

    def test_set_running_stop(self):
        self._register()
        running = make_ws(name="kodel")
        stopped = make_ws(name="kodel", transition="stop")
        with mock.patch.object(baton, "coder_workspace_of",
                               side_effect=[running, stopped]), \
                mock.patch.object(baton, "coder_workspace_transition") as trans, \
                mock.patch.object(baton, "coder_workspaces_invalidate"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "coldstart_note"), \
                mock.patch.object(baton, "coldstart_mark"), \
                mock.patch.object(baton, "flush_messages_before_stop") as flush:
            res = baton.pod_set_running("kodel", False)
        trans.assert_called_once_with("kodel", "stop", wait_s=0)
        flush.assert_called_once_with("kodel")
        self.assertFalse(res["running"])


class PodsListTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.patch = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.patch.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.PODS_CACHE.update(at=0.0, data=None)

    def tearDown(self):
        self.patch.stop()
        self.d.cleanup()

    def test_coder_rows_without_kubectl(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://coder.example.com/@kigawa/kodel/apps/opencode",
            "coder": {"workspace": "kodel", "url": "https://coder.example.com",
                      "user": "kigawa", "app": "opencode"}})
        with mock.patch.object(baton, "kubectl_run",
                               side_effect=baton.RelayError("kubectl がありません", 503)), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"kodel": make_ws(name="kodel")}):
            data = baton.pods_list(refresh=True)
        row = data["pods"][0]
        self.assertEqual(row["short"], "kodel")
        self.assertEqual(row["provider"], "coder")
        self.assertEqual(row["state"], "running")
        self.assertEqual(row["running"], 1)
        self.assertEqual(row["service"]["url"],
                         "https://coder.example.com/@kigawa/kodel/apps/opencode")

    def test_stopped_coder_row(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://a/x",
            "coder": {"workspace": "kodel"}})
        stopped = make_ws(name="kodel", transition="stop")
        with mock.patch.object(baton, "kubectl_run",
                               side_effect=baton.RelayError("kubectl なし", 503)), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"kodel": stopped}):
            data = baton.pods_list(refresh=True)
        self.assertEqual(data["pods"][0]["state"], "stopped")
        self.assertEqual(data["pods"][0]["running"], 0)

    def test_k8s_error_raised_without_coder_backends(self):
        with mock.patch.object(baton, "kubectl_run",
                               side_effect=baton.RelayError("kubectl がありません", 503)):
            with self.assertRaises(baton.RelayError):
                baton.pods_list(refresh=True)


class ColdstartTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.patch = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.patch.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.COLDSTART["last"].clear()
        baton.COLDSTART["waking"].clear()

    def tearDown(self):
        self.patch.stop()
        self.d.cleanup()

    def _register(self, name="kodel"):
        baton.create_backend_entry({
            "name": name, "url": "https://coder.example.com/@kigawa/kodel/apps/opencode",
            "coder": {"workspace": name, "url": "https://coder.example.com"}})

    def test_scale_up_starts_stopped_workspace(self):
        self._register()
        stopped = make_ws(name="kodel", transition="stop")
        with mock.patch.object(baton, "coder_workspace_of", return_value=stopped), \
                mock.patch.object(baton, "coder_workspace_transition") as trans, \
                mock.patch.object(baton, "coldstart_note"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "coder_workspaces_invalidate"):
            self.assertTrue(baton._coldstart_scale_up("kodel"))
        trans.assert_called_once_with("kodel", "start", wait_s=0)

    def test_scale_up_noop_when_running(self):
        self._register()
        running = make_ws(name="kodel")
        with mock.patch.object(baton, "coder_workspace_of", return_value=running), \
                mock.patch.object(baton, "coder_workspace_transition") as trans, \
                mock.patch.object(baton, "coldstart_note"):
            self.assertFalse(baton._coldstart_scale_up("kodel"))
        trans.assert_not_called()

    def test_scale_up_unknown_when_workspace_missing(self):
        self._register()
        with mock.patch.object(baton, "coder_workspace_of", return_value=None), \
                mock.patch.object(baton, "coldstart_note"):
            self.assertIsNone(baton._coldstart_scale_up("kodel"))

    def test_pod_up_treats_proxy_errors_as_down(self):
        self._register()
        # トークンの有無は環境依存なので固定する（CI には coder の設定が無い）。
        with mock.patch.object(baton, "coder_token", return_value="tok"):
            # 停止中のワークスペースは 400（"Workspace Offline"）を返す（実機確認）。
            for code in (400, 404, 502, 503, 504):
                with self.subTest(code=code):
                    err = baton.RelayError(f"OpenCode GET /api/info が {code} を返しました", code)
                    with mock.patch.object(baton, "_oc_request_to", side_effect=err):
                        self.assertFalse(baton.coldstart_pod_up("kodel", timeout=1))
            # OpenCode 側の拒否（401/403）は「動いている」とみなす。
            for code in (401, 403):
                with self.subTest(code=code):
                    err = baton.RelayError(f"OpenCode GET /api/info が {code} を返しました", code)
                    with mock.patch.object(baton, "_oc_request_to", side_effect=err):
                        self.assertTrue(baton.coldstart_pod_up("kodel", timeout=1))

    def test_idle_tick_stops_idle_coder_backend(self):
        self._register()
        running = make_ws(name="kodel")
        baton.COLDSTART["last"]["kodel"] = time.time() - 100000
        with mock.patch.object(baton, "coldstart_config",
                               return_value={"enabled": True, "idleMinutes": 5}), \
                mock.patch.object(baton, "coldstart_targets",
                                  return_value={"kodel": "opencode-backend-kodel"}), \
                mock.patch.object(baton, "coder_workspaces",
                                  return_value={"kodel": running}), \
                mock.patch.object(baton, "coder_workspace_transition") as trans, \
                mock.patch.object(baton, "coldstart_flush_messages"), \
                mock.patch.object(baton, "message_cache_disk_flush"), \
                mock.patch.object(baton, "coldstart_inflight", return_value=False), \
                mock.patch.object(baton, "coldstart_waking", return_value=False), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "terminal_sessions_open", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=False), \
                mock.patch.object(baton, "coldstart_note"), \
                mock.patch.object(baton, "coldstart_mark"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "coder_workspaces_invalidate"):
            stopped = baton.coldstart_idle_tick()
        trans.assert_called_once_with("kodel", "stop", wait_s=0)
        self.assertEqual(stopped, ["kodel"])


class TerminalTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.patch = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.patch.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        self.patch.stop()
        self.d.cleanup()

    def test_coder_backend_uses_coder_ssh(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://a/x", "coder": {"workspace": "kodel"}})
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_configured", return_value=True), \
                mock.patch.object(baton.shutil, "which", return_value="/usr/bin/coder"), \
                mock.patch.object(baton, "coder_cli_config", return_value="/tmp/ccfg"):
            argv = baton.terminal_pty_argv("kodel", "/home/kigawa/dev/x")
        self.assertIn("ssh", argv)
        self.assertIn("kodel", argv)
        self.assertEqual(argv[0], "env")
        self.assertIn("CODER_CONFIG_DIR=/tmp/ccfg", argv)
        self.assertIn("mkdir -p", argv[-1])
        # coder ssh は引数を空白でつなぐので、引用済みの1つの文字列で渡す。
        self.assertEqual(argv[-2], "--")
        self.assertEqual(baton.shlex.split(argv[-1])[:2], ["/bin/sh", "-c"])

    def test_missing_coder_cli_is_clear_error(self):
        baton.create_backend_entry({
            "name": "kodel", "url": "https://a/x", "coder": {"workspace": "kodel"}})
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_configured", return_value=True), \
                mock.patch.object(baton.shutil, "which", return_value=None):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.terminal_pty_argv("kodel", "/home/kigawa/dev/x")
        self.assertIn("coder CLI", str(ctx.exception))

    def test_k8s_backend_unchanged(self):
        baton.create_backend_entry({"name": "docs", "url": "http://x:1"})
        argv = baton.terminal_pty_argv("docs", "/home/kigawa/dev/x")
        self.assertIn("exec", argv)
        self.assertIn("deploy/opencode-backend-docs", argv)


class ApiShapeTest(unittest.TestCase):
    """実機（coder.kigawa.net, 2026-12-20）で確認した応答形に合わせる。"""

    def test_templates_response_is_a_list(self):
        # GET /api/v2/templates は {"templates": [...]} ではなく配列で返る。
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_api",
                                  return_value=[{"name": "kubernetes", "id": "tpl-1"},
                                                {"name": "keruta", "id": "tpl-2"}]):
            self.assertEqual(baton.coder_template_id("keruta", SETTINGS), "tpl-2")

    def test_templates_response_object_form_still_works(self):
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_api",
                                  return_value={"templates": [{"name": "kubernetes",
                                                              "id": "tpl-1"}]}):
            self.assertEqual(baton.coder_template_id("kubernetes", SETTINGS), "tpl-1")

    def test_templates_missing_is_404(self):
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "coder_api", return_value=[]):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_template_id("nope", SETTINGS)
        self.assertEqual(ctx.exception.status, 404)

    def test_workspaces_uses_list_endpoint(self):
        # /api/v2/users/{user}/workspaces は GET 不在（405）。一覧は /api/v2/workspaces。
        seen = {}

        def fake_api(method, path, **kw):
            seen.update(method=method, path=path)
            return {"count": 1, "workspaces": [{"name": "kodel"}]}

        baton.coder_workspaces_invalidate()
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.dict("os.environ", {"CODER_SESSION_TOKEN": "t"}), \
                mock.patch.object(baton, "coder_api", side_effect=fake_api):
            out = baton.coder_workspaces(SETTINGS, refresh=True)
        self.assertEqual(seen["path"], "/api/v2/workspaces?owner=kigawa")
        self.assertEqual(out["kodel"]["name"], "kodel")

    def test_workspaces_defaults_to_me(self):
        seen = {}
        settings = dict(SETTINGS, user="")

        def fake_api(method, path, **kw):
            seen["path"] = path
            return {"workspaces": []}

        baton.coder_workspaces_invalidate()
        with mock.patch.object(baton, "coder_settings", return_value=settings), \
                mock.patch.dict("os.environ", {"CODER_SESSION_TOKEN": "t"}), \
                mock.patch.object(baton, "coder_api", side_effect=fake_api):
            baton.coder_workspaces(settings, refresh=True)
        self.assertEqual(seen["path"], "/api/v2/workspaces?owner=me")


class ApiErrorTest(unittest.TestCase):
    def setUp(self):
        # トークンの経路を閉じる（このホストのシークレット・環境変数に依存しない）。
        self.patches = [
            mock.patch.dict(os.environ, {"CODER_SESSION_TOKEN": ""}),
            mock.patch.object(baton, "coder_secret_token", return_value=""),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def _http_error(self, code, payload=b'{"message":"nope"}'):
        return urllib.error.HTTPError("https://coder.example.com/api", code,
                                      "err", {}, io.BytesIO(payload))

    def test_unauthorized_is_clear(self):
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "_urlopen_total",
                                  side_effect=self._http_error(401)):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_api("GET", "/api/v2/users/me")
        self.assertIn("認証", str(ctx.exception))
        self.assertEqual(ctx.exception.status, 502)

    def test_not_found_ok_returns_none(self):
        for code in (404, 410):  # 削除済みは 410 Gone（実機）
            with self.subTest(code=code):
                with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                        mock.patch.object(baton, "_urlopen_total",
                                          side_effect=self._http_error(code)):
                    self.assertIsNone(baton.coder_api("GET", "/api/v2/workspaces/x",
                                                      not_found_ok=True))

    def test_not_found_raises_without_flag(self):
        with mock.patch.object(baton, "coder_settings", return_value=SETTINGS), \
                mock.patch.object(baton, "_urlopen_total",
                                  side_effect=self._http_error(404)):
            with self.assertRaises(baton.RelayError):
                baton.coder_api("GET", "/api/v2/workspaces/x")

    def test_missing_url_is_503(self):
        with mock.patch.object(baton, "coder_settings",
                               return_value=dict(SETTINGS, url="")):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_api("GET", "/api/v2/users/me")
        self.assertEqual(ctx.exception.status, 503)

    def test_missing_token_is_503(self):
        with mock.patch.object(baton, "coder_settings",
                               return_value=dict(SETTINGS, token="", tokenFile="/no/such")):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.coder_api("GET", "/api/v2/users/me")
        self.assertEqual(ctx.exception.status, 503)

    def test_token_file_json(self):
        d = tempfile.TemporaryDirectory()
        try:
            path = pathlib.Path(d.name) / "coder-token"
            path.write_text(json.dumps({"session": "abc"}), encoding="utf-8")
            token = baton.coder_token(dict(SETTINGS, token="", tokenFile=str(path)))
            self.assertEqual(token, "abc")
        finally:
            d.cleanup()


class CoderSecretTest(unittest.TestCase):
    """トークンの正本はシークレット store（MCP の put_secret で入れる）。"""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.d.name) / "pods"
        self.patches = [
            mock.patch.object(baton, "POD_PASSWORD_BASE", self.base),
            mock.patch.dict(os.environ, {"CODER_SESSION_TOKEN": ""}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.d.cleanup()

    def _write(self, value):
        path = baton.coder_secret_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")

    def test_path_is_main_scope(self):
        # MCP の put_secret（backend 省略＝main）が書く場所と一致する。
        self.assertEqual(baton.coder_secret_path(),
                         self.base / "main" / "secrets" / "coder-token")

    def test_reads_plain_and_json(self):
        self.assertEqual(baton.coder_secret_token(), "")
        self._write("abc\n")
        self.assertEqual(baton.coder_secret_token(), "abc")
        self._write(json.dumps({"session": "xyz"}))
        self.assertEqual(baton.coder_secret_token(), "xyz")

    def test_env_wins_over_secret(self):
        self._write("from-secret")
        with mock.patch.dict(os.environ, {"CODER_SESSION_TOKEN": "from-env"}):
            self.assertEqual(baton.coder_token(SETTINGS), "from-env")

    def test_secret_wins_over_config_and_file(self):
        self._write("from-secret")
        self.assertEqual(
            baton.coder_token(dict(SETTINGS, token="from-config",
                                   tokenFile="/no/such")),
            "from-secret")

    def test_config_wins_over_file(self):
        self.assertEqual(
            baton.coder_token(dict(SETTINGS, token="from-config",
                                   tokenFile="/no/such")),
            "from-config")

    def test_file_is_last_resort(self):
        path = pathlib.Path(self.d.name) / "coder-token"
        path.write_text(json.dumps({"session": "from-file"}), encoding="utf-8")
        self.assertEqual(
            baton.coder_token(dict(SETTINGS, token="", tokenFile=str(path))),
            "from-file")


class SettingsTest(unittest.TestCase):
    def test_config_and_env_merge(self):
        conf = {"coder": {"url": "https://from-config/", "user": "u1",
                          "template": "kubernetes", "app": "oc",
                          "parameters": {"repo": "r"}}}
        with mock.patch.object(baton, "load_config", return_value=conf), \
                mock.patch.dict("os.environ", {"CODER_URL": "https://from-env"},
                                clear=False):
            s = baton.coder_settings()
        self.assertEqual(s["url"], "https://from-env")
        self.assertEqual(s["user"], "u1")
        self.assertEqual(s["parameters"], {"repo": "r"})

    def test_defaults(self):
        with mock.patch.object(baton, "load_config", return_value={}):
            s = baton.coder_settings()
        self.assertEqual(s["app"], "opencode")
        self.assertEqual(s["url"], "")


class BackendConnTest(unittest.TestCase):
    """アプリプロキシは Coder-Session-Token が無いと SPA を返す（実機確認）。"""

    def test_coder_backend_carries_session_token(self):
        backend = {"name": "d1", "url": "https://c.example/@kigawa/d1/apps/opencode",
                   "coder": {"workspace": "d1"}}
        with mock.patch.object(baton, "coder_token", return_value="tok-1"):
            conn = baton.backend_conn(backend)
        self.assertEqual(conn.headers["Coder-Session-Token"], "tok-1")
        # 既存コードの unpack が壊れないこと
        url, username, password = conn
        self.assertEqual(url, "https://c.example/@kigawa/d1/apps/opencode")
        self.assertEqual(username, "opencode")

    def test_plain_backend_has_no_headers(self):
        conn = baton.backend_conn({"name": "m", "url": "http://x:1"})
        self.assertEqual(getattr(conn, "headers", None), None)
        self.assertEqual(conn, ("http://x:1", "opencode", ""))

    def test_missing_token_fails_loudly(self):
        backend = {"name": "d1", "url": "https://c.example/a", "coder": {}}
        with mock.patch.object(baton, "coder_token", return_value=""):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.backend_conn(backend)
        self.assertEqual(ctx.exception.status, 503)
        self.assertIn("coder-token", str(ctx.exception))

    def test_token_error_aborts_before_sending(self):
        # トークン無しだと Coder は 200 でダッシュボード HTML を返し、
        # 「OpenCode が壊れた」に見える。送信前に断る。
        conn = baton.BackendConn("https://c.example/a", "opencode", "",
                                 {}, "no token")
        with mock.patch.object(baton, "_urlopen_total") as urlopen:
            with self.assertRaises(baton.RelayError) as ctx:
                baton._oc_request_to(conn, "GET", "/api/info", None, 5)
        self.assertEqual(ctx.exception.status, 503)
        urlopen.assert_not_called()

    def test_headers_reach_the_request(self):
        conn = baton.BackendConn("https://c.example/a", "opencode", "",
                                 {"Coder-Session-Token": "tok-9"})
        seen = {}

        def fake_urlopen(request, timeout):
            seen.update(headers=dict(request.header_items()))
            return b'{"ok": true}'

        with mock.patch.object(baton, "_urlopen_total", side_effect=fake_urlopen):
            baton._oc_request_to(conn, "GET", "/api/info", None, 5)
        self.assertEqual(seen["headers"]["Coder-session-token"], "tok-9")
        self.assertIn("Authorization", seen["headers"])


class BackendConnTest(unittest.TestCase):
    """アプリプロキシは Coder-Session-Token が無いと SPA を返す（実機確認）。"""

    def test_coder_backend_carries_session_token(self):
        backend = {"name": "d1", "url": "https://c.example/@kigawa/d1/apps/opencode",
                   "coder": {"workspace": "d1"}}
        with mock.patch.object(baton, "coder_token", return_value="tok-1"):
            conn = baton.backend_conn(backend)
        self.assertEqual(conn.headers["Coder-Session-Token"], "tok-1")
        # 既存コードの unpack が壊れないこと
        url, username, password = conn
        self.assertEqual(url, "https://c.example/@kigawa/d1/apps/opencode")
        self.assertEqual(username, "opencode")

    def test_plain_backend_has_no_headers(self):
        conn = baton.backend_conn({"name": "m", "url": "http://x:1"})
        self.assertEqual(getattr(conn, "headers", None), None)
        self.assertEqual(conn, ("http://x:1", "opencode", ""))

    def test_missing_token_fails_loudly(self):
        backend = {"name": "d1", "url": "https://c.example/a", "coder": {}}
        with mock.patch.object(baton, "coder_token", return_value=""):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.backend_conn(backend)
        self.assertEqual(ctx.exception.status, 503)
        self.assertIn("coder-token", str(ctx.exception))

    def test_token_error_aborts_before_sending(self):
        # トークン無しだと Coder は 200 でダッシュボード HTML を返し、
        # 「OpenCode が壊れた」に見える。送信前に断る。
        conn = baton.BackendConn("https://c.example/a", "opencode", "",
                                 {}, "no token")
        with mock.patch.object(baton, "_urlopen_total") as urlopen:
            with self.assertRaises(baton.RelayError) as ctx:
                baton._oc_request_to(conn, "GET", "/api/info", None, 5)
        self.assertEqual(ctx.exception.status, 503)
        urlopen.assert_not_called()

    def test_headers_reach_the_request(self):
        conn = baton.BackendConn("https://c.example/a", "opencode", "",
                                 {"Coder-Session-Token": "tok-9"})
        seen = {}

        def fake_urlopen(request, timeout):
            seen.update(headers=dict(request.header_items()))
            return b'{"ok": true}'

        with mock.patch.object(baton, "_urlopen_total", side_effect=fake_urlopen):
            baton._oc_request_to(conn, "GET", "/api/info", None, 5)
        self.assertEqual(seen["headers"]["Coder-session-token"], "tok-9")
        self.assertIn("Authorization", seen["headers"])


class CliConfigTest(unittest.TestCase):
    def test_writes_url_and_session_files_for_coder_cli(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = pathlib.Path(d) / "coder-cli"
            with mock.patch.object(baton, "CODER_CONFIG_DIR", str(cfg)):
                result = baton.coder_cli_config(
                    token="tok-min", settings={"url": "https://coder.example.com"})
            self.assertEqual(result, str(cfg))
            self.assertEqual((cfg / "url").read_text(encoding="utf-8"),
                             "https://coder.example.com")
            self.assertEqual((cfg / "session").read_text(encoding="utf-8"),
                             "tok-min")
            self.assertFalse((cfg / "config.json").exists())
            self.assertEqual((cfg / "url").stat().st_mode & 0o777, 0o600)
            self.assertEqual((cfg / "session").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
