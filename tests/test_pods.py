"""Pod管理(Kubernetes): 複製変換・kubectl連携・API配線。"""
import importlib.machinery
import importlib.util
import json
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
        svc = {"metadata": {"name": "opencode-backend-baton"},
               "spec": {"ports": [{"port": 80, "nodePort": 30081}]},
               "status": {}}
        cloned = baton.clone_k8s_for_pod(svc, "baton", "docs")
        stripped = baton.strip_service_nodeports(cloned)
        self.assertEqual(stripped["metadata"]["name"], "opencode-backend-docs")
        self.assertNotIn("nodePort", stripped["spec"]["ports"][0])
        self.assertNotIn("status", stripped)

    def test_template_has_placeholders(self):
        spec = baton._pod_template_spec("docs")
        dep = spec["deployment"]
        self.assertEqual(dep["metadata"]["name"], "opencode-backend-docs")
        self.assertEqual(dep["spec"]["replicas"], 0)
        svc = spec["service"]
        self.assertEqual(svc["spec"]["type"], "NodePort")
        self.assertEqual(spec["pvc"]["metadata"]["name"],
                         "opencode-backend-docs-scratch")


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
        pods = {"items": [{"metadata": {"name": "opencode-backend-baton-abc"},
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
            None,  #PVC 無し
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
                mock.patch.object(baton, "Path") as path_cls:
            path_cls.side_effect = lambda *a, **k: pathlib.Path(*a, **k)
            res = baton.pod_create("docs", from_short="baton",
                                   wait_ready_s=5, wait_password_s=0)
        self.assertEqual(res["short"], "docs")
        self.assertEqual(res["nodePort"], 30082)
        self.assertTrue(res["started"])
        self.assertIn("Deployment", applied)
        raw = json.loads(self.f.read_text(encoding="utf-8"))
        entry = next(b for b in raw["backends"] if b["name"] == "docs")
        self.assertEqual(entry["url"], "http://192.168.1.242:30082")
        self.assertTrue(entry["password_file"].endswith(
            "/pods/docs/opencode/pod.password"))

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
                mock.patch.object(baton, "kubectl_scale", return_value="s") as sc:
            res = baton.pod_set_running("docs", False)
            self.assertFalse(res["running"])
            sc.assert_called_once_with("opencode-backend-docs", 0)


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
        self.assertIn('if path == "/pods":', SOURCE)
        self.assertIn('parts[0] == "pods" and parts[2] in ("start", "stop")', SOURCE)
        self.assertIn('parts[0] == "pods"', SOURCE)


if __name__ == "__main__":
    unittest.main()
