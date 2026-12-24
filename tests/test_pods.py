"""Pod管理(Kubernetes): 複製変換・kubectl連携・API配線。"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_pods", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_pods", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def fake_completed(returncode=0, stdout=b"", stderr=b""):
    return subprocess.CompletedProcess(args=["kubectl"], returncode=returncode,
                                       stdout=stdout, stderr=stderr)


DEPLOY_FIXTURE = {
    "apiVersion": "apps/v1", "kind": "Deployment",
    "metadata": {"name": "opencode-backend-baton", "namespace": "kigawa-net-opencode",
                 "uid": "x", "resourceVersion": "1",
                 "annotations": {"deployment.kubernetes.io/revision": "3"}},
    "spec": {"replicas": 1,
             "selector": {"matchLabels": {"app": "opencode-backend-baton"}},
             "template": {"metadata": {"labels": {"app": "opencode-backend-baton"}},
                          "spec": {"containers": [{
                              "name": "opencode", "image": "img:1",
                              "env": [
                                  {"name": "XDG_STATE_HOME",
                                   "value": "/nfs/state/pods/baton"},
                                  {"name": "OPENCODE_PASSWORD_FILE",
                                   "value": "/nfs/state/pods/baton/opencode/pod.password"},
                              ]}]}}},
    "status": {"readyReplicas": 1},
}


class PodNamingTest(unittest.TestCase):
    def test_full_and_short(self):
        self.assertEqual(baton.pod_full_of("baton"), "opencode-backend-baton")
        self.assertEqual(baton.pod_full_of("main"), "opencode-backend")
        self.assertEqual(baton.pod_short_of("opencode-backend-baton"), "baton")
        self.assertEqual(baton.pod_short_of("opencode-backend"), "main")
        self.assertIsNone(baton.pod_short_of("other-deploy"))
        self.assertIsNone(baton.pod_short_of("opencode-backend-"))

    def test_password_file(self):
        self.assertTrue(baton.pod_password_file("docs").endswith(
            "/pods/docs/opencode/pod.password"))


class CloneTransformTest(unittest.TestCase):
    def test_deploy_clone(self):
        cloned = baton.clone_k8s_for_pod(
            json.loads(json.dumps(DEPLOY_FIXTURE)), "baton", "docs")
        self.assertEqual(cloned["metadata"]["name"], "opencode-backend-docs")
        self.assertNotIn("status", cloned)
        self.assertNotIn("uid", cloned["metadata"])
        env = {e["name"]: e["value"] for e in
               cloned["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(env["XDG_STATE_HOME"], "/nfs/state/pods/docs")
        self.assertEqual(env["OPENCODE_PASSWORD_FILE"],
                         "/nfs/state/pods/docs/opencode/pod.password")
        sel = cloned["spec"]["selector"]["matchLabels"]["app"]
        self.assertEqual(sel, "opencode-backend-docs")

    def test_service_nodeport_stripped(self):
        svc = {"kind": "Service",
               "metadata": {"name": "opencode-backend-baton"},
               "spec": {"clusterIP": "10.0.0.1", "clusterIPs": ["10.0.0.1"],
                        "healthCheckNodePort": 30099,
                        "ports": [{"port": 80, "nodePort": 30081}]},
               "status": {}}
        cloned = baton.clone_k8s_for_pod(svc, "baton", "docs")
        stripped = baton.strip_service_nodeports(cloned)
        self.assertEqual(stripped["metadata"]["name"], "opencode-backend-docs")
        self.assertNotIn("nodePort", stripped["spec"]["ports"][0])
        self.assertNotIn("clusterIP", stripped["spec"])
        self.assertNotIn("clusterIPs", stripped["spec"])
        self.assertNotIn("healthCheckNodePort", stripped["spec"])
        self.assertNotIn("status", stripped)

    def test_argocd_tracking_and_owner_stripped(self):
        obj = {"kind": "Deployment",
               "metadata": {"name": "opencode-backend-baton",
                            "ownerReferences": [{"kind": "X", "name": "y"}],
                            "labels": {"app": "opencode-backend-baton",
                                       "app.kubernetes.io/instance": "argocd"},
                            "annotations": {
                                "argocd.argoproj.io/tracking-id": "app:apps/Deployment:ns/x",
                                "argocd.argoproj.io/sync-options": "Prune=false"}}}
        cloned = baton.clone_k8s_for_pod(obj, "baton", "docs")
        md = cloned["metadata"]
        self.assertNotIn("ownerReferences", md)
        self.assertNotIn("app.kubernetes.io/instance", md.get("labels", {}))
        self.assertNotIn("argocd.argoproj.io/tracking-id", md["annotations"])
        # 管理外の印（prune 対象にしない）は付く。
        self.assertIn("Prune=false", md["annotations"]["argocd.argoproj.io/sync-options"])

    def test_pvc_binding_stripped(self):

        pvc = {"kind": "PersistentVolumeClaim",
               "metadata": {"name": "opencode-backend-baton-scratch",
                            "annotations": {
                                "pv.kubernetes.io/bind-completed": "yes",
                                "pv.kubernetes.io/bound-by-controller": "yes"}},
               "spec": {"volumeName": "pvc-xxx",
                        "resources": {"requests": {"storage": "20Gi"}}},
               "status": {}}
        cloned = baton.clone_k8s_for_pod(pvc, "baton", "docs")
        stripped = baton._strip_k8s_runtime(cloned)
        self.assertEqual(stripped["metadata"]["name"],
                         "opencode-backend-docs-scratch")
        self.assertNotIn("volumeName", stripped["spec"])
        self.assertNotIn("pv.kubernetes.io/bind-completed",
                         stripped["metadata"]["annotations"])
        self.assertNotIn("status", stripped)

    def test_template_has_placeholders(self):
        spec = baton._pod_template_spec("docs")
        dep = spec["deployment"]
        self.assertEqual(dep["metadata"]["name"], "opencode-backend-docs")
        self.assertEqual(dep["spec"]["replicas"], 0)
        svc = spec["service"]
        self.assertEqual(svc["spec"]["type"], "NodePort")
        self.assertEqual(spec["pvc"]["metadata"]["name"],
                         "opencode-backend-docs-data")
        env = {e["name"]: e["value"] for e in
               dep["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(env["XDG_DATA_HOME"], "/data/opencode")
        self.assertEqual(env["XDG_STATE_HOME"], "/data/opencode/state/pods/docs")
        # NFS は使わず、pod ごとの data/workspace PVC をマウントする。
        podspec = dep["spec"]["template"]["spec"]
        self.assertNotIn("nfs", json.dumps(podspec))
        volumes = {v["name"]: v for v in podspec["volumes"]}
        self.assertEqual(volumes["workspace"]["persistentVolumeClaim"],
                         {"claimName": "opencode-backend-docs-workspace"})
        mounts = {m["name"]: m["mountPath"] for m in
                  podspec["containers"][0]["volumeMounts"]}
        self.assertEqual(mounts["workspace"], "/home/kigawa/dev")
        self.assertEqual(spec["workspace_pvc"]["metadata"]["name"],
                         "opencode-backend-docs-workspace")


class PodServiceAccountTest(unittest.TestCase):
    def test_ensure_sets_name(self):
        deploy = json.loads(json.dumps(DEPLOY_FIXTURE))
        out = baton.ensure_service_account(deploy)
        self.assertEqual(out["spec"]["template"]["spec"]["serviceAccountName"],
                         baton.POD_SERVICE_ACCOUNT)

    def test_ensure_explicit_name(self):
        out = baton.ensure_service_account(json.loads(json.dumps(DEPLOY_FIXTURE)), "x")
        self.assertEqual(out["spec"]["template"]["spec"]["serviceAccountName"], "x")

    def test_ensure_missing_spec_is_500(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.ensure_service_account({"spec": {}})
        self.assertEqual(ctx.exception.status, 500)

    def test_template_uses_service_account(self):
        dep = baton._pod_template_deploy("docs")
        self.assertEqual(dep["spec"]["template"]["spec"]["serviceAccountName"],
                         baton.POD_SERVICE_ACCOUNT)


class KubectlRunTest(unittest.TestCase):
    def test_missing_binary_is_503(self):
        with mock.patch.object(baton.subprocess, "run",
                               side_effect=FileNotFoundError):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.kubectl_run(["get", "pods"])
            self.assertEqual(ctx.exception.status, 503)

    def test_nonzero_is_502(self):
        with mock.patch.object(baton.subprocess, "run",
                               return_value=fake_completed(1, b"", b"boom")):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.kubectl_run(["get", "pods"])
            self.assertEqual(ctx.exception.status, 502)
            self.assertIn("boom", str(ctx.exception))

    def test_get_missing_returns_none(self):
        with mock.patch.object(baton.subprocess, "run", return_value=fake_completed(
                1, b"", b'Error from server (NotFound): deployments "x" not found')):
            self.assertIsNone(baton.kubectl_get("deploy", "x"))

    def test_get_ok(self):
        with mock.patch.object(baton.subprocess, "run", return_value=fake_completed(
                0, json.dumps({"kind": "Deployment"}).encode())):
            self.assertEqual(baton.kubectl_get("deploy", "x")["kind"], "Deployment")


class PodsListTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.f.write_text(json.dumps(
            {"default": "baton",
             "backends": [{"name": "baton", "url": "http://h:30081"}]}),
            encoding="utf-8")
        self.patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.f),
            mock.patch.object(baton, "PODS_CACHE", {"at": 0.0, "data": None}),
        ]
        for p in self.patches:
            p.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def _fake_kubectl(self, stdout_map):
        def run(cmd, **kwargs):
            joined = " ".join(cmd)
            for key, payload in stdout_map.items():
                if key in joined:
                    return fake_completed(0, json.dumps(payload).encode())
            raise AssertionError("unexpected kubectl: " + joined)
        return run

    def test_list_merges_registration(self):
        deploys = {"items": [dict(DEPLOY_FIXTURE)]}
        services = {"items": [{"metadata": {"name": "opencode-backend-baton"},
                               "spec": {"clusterIP": "10.0.0.1",
                                        "ports": [{"port": 80,
                                                   "nodePort": 30081}]}}]}
        pods = {"items": [{"metadata": {"name": "opencode-backend-baton-abc",
                                        "labels": {"app": "opencode-backend-baton"}},
                           "status": {"phase": "Running"}},
                          {"metadata": {"name": "opencode-backend-infra-xyz",
                                        "labels": {"app": "opencode-backend-infra"}},
                           "status": {"phase": "Running"}}]}
        with mock.patch.object(baton.subprocess, "run", side_effect=self._fake_kubectl({
                "get deploy": deploys, "get svc": services, "get pods": pods})):
            data = baton.pods_list(refresh=True)
        self.assertEqual(len(data["pods"]), 1)
        row = data["pods"][0]
        self.assertEqual(row["short"], "baton")
        self.assertEqual(row["service"]["nodePort"], 30081)
        self.assertTrue(row["backend"]["registered"])
        self.assertEqual(row["running"], 1)


class PodCreateDeleteTest(unittest.TestCase):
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

    def test_create_registers_backend(self):
        svc_new = {"metadata": {"name": "opencode-backend-docs"},
                   "spec": {"ports": [{"port": 80, "nodePort": 30082}]}}
        gets = [
            None,  #同名 deploy 無し
            json.loads(json.dumps(DEPLOY_FIXTURE)),  #複製元 deploy
            {"kind": "Service",
             "metadata": {"name": "opencode-backend-baton"},  #複製元 svc
             "spec": {"ports": [{"port": 80, "nodePort": 30081}]}},
            None,  #gh PVC（複製元には無い）
            None,  #data PVC（新規）
            None,  #workspace PVC（新規）
            svc_new,  #作成後の svc 読み直し
            {"status": {"readyReplicas": 1}},  #起動待ち
        ]
        applied = []

        def fake_get(kind, name):
            return gets.pop(0) if gets else None

        with mock.patch.object(baton, "kubectl_get", side_effect=fake_get), \
                mock.patch.object(baton, "kubectl_apply",
                                  side_effect=lambda o: applied.append(o["kind"]) or "ok"), \
                mock.patch.object(baton, "kubectl_scale", return_value="scaled"), \
                mock.patch.object(baton, "pod_seed", return_value=[]), \
                mock.patch.object(baton, "POD_PASSWORD_BASE",
                                  pathlib.Path(self.d.name) / "pods"), \
                mock.patch.dict(os.environ, {"KUBERNETES_SERVICE_HOST": "10.0.0.1"}), \
                mock.patch.object(baton, "Path") as path_cls:
            path_cls.side_effect = lambda *a, **k: pathlib.Path(*a, **k)
            res = baton.pod_create("docs", from_short="baton",
                                   wait_ready_s=5, wait_password_s=0)
        self.assertEqual(res["short"], "docs")
        self.assertEqual(res["nodePort"], 30082)
        self.assertTrue(res["started"])
        self.assertIn("Deployment", applied)
        # NFS を使わず、pod ごとの data/workspace PVC を作る。
        self.assertEqual(applied.count("PersistentVolumeClaim"), 3)  # gh/data/workspace
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        entry = next(b for b in raw["backends"] if b["name"] == "docs")
        # v0.10.494 でクラスタ内は IP+nodePort ではなくサービス名にする
        # （8aa3b8e の実装変更に test_pods 側が追随していなかった）。
        self.assertEqual(entry["url"], "http://opencode-backend-docs")
        self.assertTrue(entry["password_file"].endswith(
            "/pods/docs/opencode/pod.password"))
        # パスワードは baton が生成する（pod が NFS を見ないため）。
        self.assertTrue(pathlib.Path(entry["password_file"]).is_file())

    def test_create_duplicate_rejected(self):
        with mock.patch.object(baton, "kubectl_get",
                               return_value={"metadata": {}}):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.pod_create("docs")
            self.assertEqual(ctx.exception.status, 409)

    def test_delete_unregisters(self):
        self.f.write_text(json.dumps(
            {"default": "docs",
             "backends": [{"name": "docs", "url": "http://h:1"}]}),
            encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        with mock.patch.object(baton, "kubectl_get",
                               return_value={"metadata": {}}), \
                mock.patch.object(baton, "kubectl_scale", return_value="s"), \
                mock.patch.object(baton, "kubectl_delete", return_value="deleted"):
            res = baton.pod_delete("docs", keep_pvc=True, unregister=True)
        self.assertEqual(res["short"], "docs")
        if self.f.exists():
            raw = json.loads(self.f.read_text(encoding="utf-8"))
            self.assertNotIn("docs", [b["name"] for b in raw["backends"]])
        # 最後の1件を消すとファイル自体が消える（単一接続に戻る）。どちらも正解。

    def test_scale(self):
        with mock.patch.object(baton, "kubectl_get",
                               return_value={"metadata": {}}), \
                mock.patch.object(baton, "kubectl_scale", return_value="s") as sc, \
                mock.patch.object(baton, "flush_messages_before_stop") as flush:
            res = baton.pod_set_running("docs", False)
            self.assertFalse(res["running"])
            sc.assert_called_once_with("opencode-backend-docs", 0)
            flush.assert_called_once_with("docs")


class PodGuiWiringTest(unittest.TestCase):
    def test_elements(self):
        for needle in [
            'id="cfg-pods"',
            'id="cfg-pod-new-name"',
            'id="cfg-pod-create"',
            "function loadPods(",
            "function createPodFromPanel(",
            'api("/pods"',
            '"/pods/" + encodeURIComponent(pod.short)',
            'pod_set_running',
            'pod_create(',
            'pod_delete(',
        ]:
            self.assertIn(needle, SOURCE, needle)

    def test_routes(self):
        self.assertIn('"/pods": _get_pods,', SOURCE)
        self.assertIn('parts[0] == "pods" and parts[2] in ("start", "stop")', SOURCE)
        self.assertIn('parts[0] == "pods"', SOURCE)


class GhShareTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        self.d.cleanup()

    def test_template_has_gh_mount(self):
        dep = baton._pod_template_spec("docs")["deployment"]
        podspec = dep["spec"]["template"]["spec"]
        volumes = {v["name"]: v for v in podspec["volumes"]}
        self.assertIn("config-gh", volumes)
        self.assertEqual(volumes["config-gh"]["persistentVolumeClaim"],
                         {"claimName": baton.GH_PVC_NAME})
        mounts = {m["name"]: m["mountPath"] for m in
                  podspec["containers"][0]["volumeMounts"]}
        self.assertEqual(mounts["config-gh"], "/home/kigawa/.config/gh")

    def test_gh_pvc_is_shared_rwx(self):
        pvc = baton._pod_template_gh_pvc()
        self.assertEqual(pvc["metadata"]["name"], baton.GH_PVC_NAME)
        self.assertEqual(pvc["spec"]["accessModes"], ["ReadWriteMany"])
        self.assertEqual(pvc["spec"]["storageClassName"], "rook-cephfs")

    def test_ensure_adds_and_idempotent(self):
        deploy = json.loads(json.dumps(DEPLOY_FIXTURE))
        out = baton.ensure_gh_mount(deploy)
        podspec = out["spec"]["template"]["spec"]
        vols = [v for v in podspec["volumes"] if v.get("name") == "config-gh"]
        self.assertEqual(len(vols), 1)
        self.assertEqual(vols[0]["persistentVolumeClaim"],
                         {"claimName": baton.GH_PVC_NAME})
        mounts = [m for m in podspec["containers"][0]["volumeMounts"]
                  if m.get("name") == "config-gh"]
        self.assertEqual(len(mounts), 1)
        self.assertEqual(mounts[0]["mountPath"], "/home/kigawa/.config/gh")
        # 二重適用しても増えない。
        again = baton.ensure_gh_mount(out)
        podspec = again["spec"]["template"]["spec"]
        self.assertEqual(
            sum(1 for v in podspec["volumes"] if v.get("name") == "config-gh"), 1)
        self.assertEqual(
            sum(1 for m in podspec["containers"][0]["volumeMounts"]
                if m.get("name") == "config-gh"), 1)

    def test_ensure_replaces_old_nfs_form(self):
        deploy = json.loads(json.dumps(DEPLOY_FIXTURE))
        podspec = deploy["spec"]["template"]["spec"]
        podspec.setdefault("volumes", []).append(
            {"name": "config-gh", "nfs": {"server": "x", "path": "/y"}})
        out = baton.ensure_gh_mount(deploy)
        vols = [v for v in out["spec"]["template"]["spec"]["volumes"]
                if v.get("name") == "config-gh"]
        self.assertEqual(len(vols), 1)
        self.assertIn("persistentVolumeClaim", vols[0])

    def test_ensure_missing_spec_is_500(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.ensure_gh_mount({"spec": {}})
        self.assertEqual(ctx.exception.status, 500)

    def test_create_applies_shared_gh_pvc(self):
        svc_new = {"metadata": {"name": "opencode-backend-docs2"},
                   "spec": {"ports": [{"port": 80, "nodePort": 30083}]}}
        gets = [
            None,  #同名 deploy 無し
            json.loads(json.dumps(DEPLOY_FIXTURE)),  #複製元 deploy
            {"kind": "Service",
             "metadata": {"name": "opencode-backend-baton"},  #複製元 svc
             "spec": {"ports": [{"port": 80, "nodePort": 30081}]}},
            None,  #gh PVC（複製元には無い）
            None,  #data PVC（新規）
            None,  #workspace PVC（新規）
            svc_new,  #作成後の svc 読み直し
            {"status": {"readyReplicas": 1}},  #起動待ち
        ]
        applied = []

        def fake_get(kind, name):
            return gets.pop(0) if gets else None

        with mock.patch.object(baton, "BACKENDS_FILE", self.f), \
                mock.patch.object(baton, "kubectl_get", side_effect=fake_get), \
                mock.patch.object(baton, "kubectl_apply",
                                  side_effect=lambda o: applied.append(
                                      (o["kind"], o["metadata"]["name"])) or "ok"), \
                mock.patch.object(baton, "kubectl_scale", return_value="scaled"), \
                mock.patch.object(baton, "pod_seed", return_value=[]), \
                mock.patch.object(baton, "POD_PASSWORD_BASE",
                                  pathlib.Path(self.d.name) / "pods"):
            baton._BACKENDS_CACHE.update(key=None, value=None)
            res = baton.pod_create("docs2", from_short="baton",
                                   wait_ready_s=5, wait_password_s=0)
        self.assertEqual(res["short"], "docs2")
        kinds = [k for k, _ in applied]
        self.assertIn("Deployment", kinds)
        gh_pvcs = [n for k, n in applied
                   if k == "PersistentVolumeClaim" and n == baton.GH_PVC_NAME]
        self.assertEqual(len(gh_pvcs), 1)
        self.assertNotIn("gh の認証", " ".join(res.get("warnings") or []))


if __name__ == "__main__":
    unittest.main()


class PodSyncImageTest(unittest.TestCase):
    """pod_sync_image: project deployment の image を base に追従する。"""

    @staticmethod
    def _deploy(name, image):
        d = json.loads(json.dumps(DEPLOY_FIXTURE))
        d["metadata"]["name"] = name
        d["spec"]["template"]["spec"]["containers"][0]["image"] = image
        return d

    def test_noop_when_same_image(self):
        ref = self._deploy("opencode-backend-baton", "img:1")
        proj = self._deploy("opencode-backend-docs", "img:1")
        with mock.patch.object(baton, "kubectl_get",
                               side_effect=[proj, ref]), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_image("docs"))
        run.assert_not_called()

    def test_follows_base_image(self):
        ref = self._deploy("opencode-backend-baton", "img:2")
        proj = self._deploy("opencode-backend-docs", "img:1")
        with mock.patch.object(baton, "kubectl_get",
                               side_effect=[proj, ref]), \
             mock.patch.object(baton, "kubectl_run") as run:
            note = baton.pod_sync_image("docs")
        self.assertIn("img:1 -> img:2", note)
        run.assert_called_once()
        args = run.call_args.args[0]
        self.assertEqual(args[:3], ["set", "image", "deploy/opencode-backend-docs"])
        self.assertEqual(args[3], "opencode=img:2")

    def test_main_pod_not_consulted(self):
        # main pod（opencode-backend）の Deployment は廃止済み。
        # 追従先の解決が複製元既定 pod だけを見ること（v0.10.475）。
        proj = self._deploy("opencode-backend-docs", "img:1")
        ref = self._deploy("opencode-backend-baton", "img:2")
        with mock.patch.object(baton, "POD_REF_DEFAULT", "baton"), \
             mock.patch.object(baton, "kubectl_get",
                               side_effect=[proj, ref]) as get, \
             mock.patch.object(baton, "kubectl_run") as run:
            note = baton.pod_sync_image("docs")
        self.assertIn("img:1 -> img:2", note)
        run.assert_called_once()
        queried = [c.args for c in get.call_args_list]
        self.assertEqual(queried, [("deploy", "opencode-backend-docs"),
                                   ("deploy", "opencode-backend-baton")])

    def test_noop_when_no_base_anywhere(self):
        # 追従先が無いときは何もしない（既存 image のまま起動）。
        proj = self._deploy("opencode-backend-docs", "img:1")
        with mock.patch.object(baton, "POD_REF_DEFAULT", "baton"), \
             mock.patch.object(baton, "kubectl_get",
                               side_effect=[proj, None]), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_image("docs"))
        run.assert_not_called()

    def test_config_image_wins(self):
        # baton.json の {"pod": {"image": ...}} が live 参照より優先。
        proj = self._deploy("opencode-backend-docs", "img:1")
        base = self._deploy("opencode-backend", "img:2")
        with mock.patch.object(baton, "load_config",
                               return_value={"pod": {"image": "img:cfg"}}), \
             mock.patch.object(baton, "kubectl_get",
                               side_effect=[proj, base]) as get, \
             mock.patch.object(baton, "kubectl_run") as run:
            note = baton.pod_sync_image("docs")
        self.assertIn("img:1 -> img:cfg", note)
        # base の live 参照は行わない
        self.assertEqual(get.call_count, 1)

    def test_env_image_wins_over_config(self):
        # BATON_POD_IMAGE は baton.json より優先。
        proj = self._deploy("opencode-backend-docs", "img:1")
        with mock.patch.dict(os.environ, {"BATON_POD_IMAGE": "img:env"}), \
             mock.patch.object(baton, "load_config",
                               return_value={"pod": {"image": "img:cfg"}}), \
             mock.patch.object(baton, "kubectl_get",
                               side_effect=[proj]) as get, \
             mock.patch.object(baton, "kubectl_run") as run:
            note = baton.pod_sync_image("docs")
        self.assertIn("img:1 -> img:env", note)
        self.assertEqual(get.call_count, 1)

    def test_base_image_uses_ref_pod(self):
        # pod_base_image は複製元既定 pod のみを見る（main pod は参照しない）。
        ref = self._deploy("opencode-backend-baton", "img:ref")
        with mock.patch.object(baton, "POD_REF_DEFAULT", "baton"), \
             mock.patch.object(baton, "kubectl_get",
                               side_effect=[ref]) as get:
            self.assertEqual(baton.pod_base_image(), "img:ref")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.args, ("deploy", "opencode-backend-baton"))
        with mock.patch.object(baton, "POD_REF_DEFAULT", "baton"), \
             mock.patch.object(baton, "kubectl_get",
                               side_effect=[None]) as get:
            self.assertIsNone(baton.pod_base_image())
        self.assertEqual(get.call_count, 1)

    def test_main_is_skipped(self):
        with mock.patch.object(baton, "kubectl_get") as get, \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_image("main"))
        get.assert_not_called()
        run.assert_not_called()


class EnsurePodSpreadTest(unittest.TestCase):
    """project pod の main 固定を外し、複数ノードへ分散させる配置に揃える。"""

    @staticmethod
    def _deploy(**spec_extra):
        d = json.loads(json.dumps(DEPLOY_FIXTURE))
        d["spec"]["template"]["spec"]["nodeSelector"] = {
            "kubernetes.io/hostname": "main"}
        d["spec"]["template"]["spec"].update(spec_extra)
        return d

    def test_removes_hostname_pin_and_adds_spread(self):
        out = baton.ensure_pod_spread(self._deploy())
        tmpl = out["spec"]["template"]
        self.assertNotIn("nodeSelector", tmpl["spec"])
        self.assertEqual(tmpl["metadata"]["labels"][baton.POD_SPREAD_LABEL], "true")
        self.assertEqual(tmpl["metadata"]["labels"]["app"],
                         "opencode-backend-baton")
        constraints = tmpl["spec"]["topologySpreadConstraints"]
        self.assertEqual(len(constraints), 1)
        self.assertEqual(constraints[0]["maxSkew"], 1)
        self.assertEqual(constraints[0]["topologyKey"], "kubernetes.io/hostname")
        self.assertEqual(constraints[0]["whenUnsatisfiable"], "ScheduleAnyway")
        self.assertEqual(constraints[0]["labelSelector"]["matchLabels"],
                         {baton.POD_SPREAD_LABEL: "true"})

    def test_keeps_other_node_selector_keys(self):
        d = self._deploy()
        d["spec"]["template"]["spec"]["nodeSelector"]["disktype"] = "ssd"
        out = baton.ensure_pod_spread(d)
        self.assertEqual(out["spec"]["template"]["spec"]["nodeSelector"],
                         {"disktype": "ssd"})

    def test_idempotent(self):
        once = baton.ensure_pod_spread(self._deploy())
        twice = baton.ensure_pod_spread(json.loads(json.dumps(once)))
        self.assertEqual(once, twice)

    def test_keeps_unrelated_spread_constraint(self):
        other = {"maxSkew": 1, "topologyKey": "topology.kubernetes.io/zone",
                 "whenUnsatisfiable": "ScheduleAnyway",
                 "labelSelector": {"matchLabels": {"app": "x"}}}
        out = baton.ensure_pod_spread(self._deploy(
            topologySpreadConstraints=[other]))
        constraints = out["spec"]["template"]["spec"]["topologySpreadConstraints"]
        self.assertEqual(len(constraints), 2)
        self.assertIn(other, constraints)

    def test_missing_spec_is_500(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.ensure_pod_spread({"spec": {}})
        self.assertEqual(ctx.exception.status, 500)

    def test_template_has_spread(self):
        dep = baton._pod_template_deploy("docs")
        tmpl = dep["spec"]["template"]
        self.assertEqual(tmpl["metadata"]["labels"][baton.POD_SPREAD_LABEL], "true")
        self.assertEqual(
            tmpl["spec"]["topologySpreadConstraints"][0]["labelSelector"]["matchLabels"],
            {baton.POD_SPREAD_LABEL: "true"})


class PodSyncPlacementTest(unittest.TestCase):
    """停止中の deployment だけ配置を分散形へ寄せる（稼働中は触らない）。"""

    @staticmethod
    def _deploy(replicas):
        d = json.loads(json.dumps(DEPLOY_FIXTURE))
        d["spec"]["replicas"] = replicas
        d["spec"]["template"]["spec"]["nodeSelector"] = {
            "kubernetes.io/hostname": "main"}
        return d

    def test_patches_stopped_deployment(self):
        proj = self._deploy(0)
        with mock.patch.object(baton, "kubectl_get", return_value=proj), \
             mock.patch.object(baton, "kubectl_run") as run:
            note = baton.pod_sync_placement("docs")
        self.assertIn("ノード分散", note)
        run.assert_called_once()
        args = run.call_args.args[0]
        self.assertEqual(args[:5],
                         ["patch", "deploy", "opencode-backend-docs", "--type", "merge"])
        self.assertEqual(args[5], "-p")
        patch = json.loads(args[6])
        self.assertIsNone(patch["spec"]["template"]["spec"]["nodeSelector"])
        self.assertEqual(
            patch["spec"]["template"]["metadata"]["labels"][baton.POD_SPREAD_LABEL],
            "true")

    def test_running_deployment_is_untouched(self):
        with mock.patch.object(baton, "kubectl_get",
                               return_value=self._deploy(1)), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_placement("docs"))
        run.assert_not_called()

    def test_noop_when_already_spread(self):
        fixed = baton.ensure_pod_spread(self._deploy(0))
        with mock.patch.object(baton, "kubectl_get", return_value=fixed), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_placement("docs"))
        run.assert_not_called()

    def test_missing_deployment_is_noop(self):
        with mock.patch.object(baton, "kubectl_get", return_value=None), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_placement("docs"))
        run.assert_not_called()

    def test_main_is_skipped(self):
        with mock.patch.object(baton, "kubectl_get") as get, \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.pod_sync_placement("main"))
        get.assert_not_called()
        run.assert_not_called()

