import unittest
from unittest import mock

ROOT = Path = None
import importlib.machinery
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_srcreq", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_srcreq", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class SecretReqCacheTest(unittest.TestCase):
    def setUp(self):
        baton.SECRET_REQ_CACHE.clear()

    def tearDown(self):
        baton.SECRET_REQ_CACHE.clear()

    def test_cache_within_ttl(self):
        # TTL 内は kubectl exec を繰り返さない（バッジの30秒ポーリングの負荷対策）。
        calls = []
        with mock.patch.object(baton, "_pod_is_running", return_value=True), \
                mock.patch.object(baton, "pod_state_dir", return_value="/x"), \
                mock.patch.object(baton, "pod_full_of", return_value="opencode-backend-docs"), \
                mock.patch.object(baton, "kubectl_run",
                                  side_effect=lambda *a, **k: calls.append(1) or "[]"):
            baton.secret_requests_from_pod("docs")
            baton.secret_requests_from_pod("docs")
        self.assertEqual(len(calls), 1)

    def test_invalidate_on_mutation(self):
        baton.SECRET_REQ_CACHE["docs"] = {"at": baton.time.time(), "items": []}
        baton.secret_req_cache_invalidate("docs")
        self.assertNotIn("docs", baton.SECRET_REQ_CACHE)
        baton.SECRET_REQ_CACHE["docs"] = {"at": baton.time.time()}
        baton.secret_req_cache_invalidate()
        self.assertEqual(baton.SECRET_REQ_CACHE, {})

    def test_stopped_pod_skips_cache(self):
        # 停止中 pod は空を返す（kubectl もキャッシュも使わない）。
        with mock.patch.object(baton, "_pod_is_running", return_value=False):
            self.assertEqual(baton.secret_requests_from_pod("docs"), [])
        self.assertNotIn("docs", baton.SECRET_REQ_CACHE)


if __name__ == "__main__":
    unittest.main()
