"""backend の接続 URL: k8s 内ではサービス名、ホストではノード IP の NodePort。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_svcurl", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_svcurl", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ServiceUrlTest(unittest.TestCase):
    def test_in_cluster_uses_service_name(self):
        with mock.patch.dict(baton.os.environ, {"KUBERNETES_SERVICE_HOST": "10.96.0.1"}):
            self.assertEqual(baton.pod_service_url(31957, "opencode-backend-one-infra"),
                             "http://opencode-backend-one-infra")

    def test_on_host_uses_node_port(self):
        env = dict(baton.os.environ)
        env.pop("KUBERNETES_SERVICE_HOST", None)
        with mock.patch.dict(baton.os.environ, env, clear=True):
            self.assertEqual(baton.pod_service_url(31957, "opencode-backend-x"),
                             f"http://{baton.POD_NODE_HOST}:31957")
            self.assertEqual(baton.pod_service_url(None, "opencode-backend-x"), "")


if __name__ == "__main__":
    unittest.main()
