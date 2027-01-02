"""Coder 専用セッションと本人認証による IntelliJ 導線。"""
import importlib.machinery
import importlib.util
import pathlib
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_ide", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_ide", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {"order": ["main", "s-abcd1234"], "default": "main", "backends": {
    "main": {"name": "main"},
    "s-abcd1234": {"name": "s-abcd1234", "sessionPod": "ses_test",
                  "coder": {"url": "https://coder.example.com", "workspace": "s-abcd1234",
                            "workspaceId": "ws-1", "user": "owner"},
                  "url": "https://coder.example.com/@owner/s-abcd1234/apps/opencode"},
}}
WS = {"id": "ws-1", "name": "s-abcd1234", "owner_name": "owner",
      "latest_build": {"transition": "stop", "status": "succeeded"}}


class CoderDefault(unittest.TestCase):
    def test_prefer_coder_when_url_configured(self):
        with mock.patch.object(baton, "load_config", return_value={}), \
                mock.patch.object(baton, "coder_settings", return_value={"url": "https://coder.example.com"}), \
                mock.patch.dict(baton.os.environ, {}, clear=True):
            self.assertEqual(baton.session_pod_provider(), "coder")

    def test_explicit_legacy(self):
        with mock.patch.object(baton, "load_config", return_value={"sessionPods": {"provider": "k8s"}}), \
                mock.patch.dict(baton.os.environ, {}, clear=True):
            self.assertEqual(baton.session_pod_provider(), "k8s")

    def test_coder_failure_does_not_fall_back(self):
        with mock.patch.object(baton, "session_pods_enabled", return_value=True), \
                mock.patch.object(baton, "session_pod_provider", return_value="coder"), \
                mock.patch.object(baton, "session_pod_create_for", side_effect=baton.RelayError("failed", 503)), \
                mock.patch.object(baton, "backend_for_new") as fallback:
            with self.assertRaises(baton.RelayError):
                baton.backend_for_new_session(CFG, "/dev/a")
            fallback.assert_not_called()

    def test_dedicated_coder_creation_no_kubectl(self):
        raw = {"default": "main", "backends": list(CFG["backends"].values())}
        cfg = {"default": "main", "order": ["main"], "backends": {"main": {"name": "main"}}}
        with mock.patch.object(baton, "session_pod_provider", return_value="coder"), \
                mock.patch.object(baton, "coder_configured", return_value=True), \
                mock.patch.object(baton, "coder_settings", return_value={"template": "template"}), \
                mock.patch.object(baton, "session_pod_name", return_value="s-abcd1234"), \
                mock.patch.object(baton.shutil, "which", return_value=None), \
                mock.patch.object(baton, "pod_create") as create, \
                mock.patch.object(baton, "ensure_pod_directory",
                                  return_value=True) as ensure_dir, \
                mock.patch.object(baton, "read_backends_raw", return_value=raw):
            self.assertEqual(baton.session_pod_create_for(cfg, "/dev/a"), "s-abcd1234")
            self.assertEqual(create.call_args.kwargs["provider"], "coder")
            self.assertTrue(create.call_args.kwargs["session_pod"])
            ensure_dir.assert_called_once_with("s-abcd1234", "/dev/a")
            self.assertIn("s-abcd1234", cfg["backends"])

    def test_dedicated_coder_creation_can_skip_directory_prepare(self):
        raw = {"default": "main", "backends": list(CFG["backends"].values())}
        cfg = {"default": "main", "order": ["main"], "backends": {"main": {"name": "main"}}}
        with mock.patch.object(baton, "session_pods_enabled", return_value=True), \
                mock.patch.object(baton, "session_pod_provider", return_value="coder"), \
                mock.patch.object(baton, "coder_configured", return_value=True), \
                mock.patch.object(baton, "coder_settings", return_value={"template": "template"}), \
                mock.patch.object(baton, "session_pod_name", return_value="s-abcd1234"), \
                mock.patch.object(baton.shutil, "which", return_value=None), \
                mock.patch.object(baton, "pod_create"), \
                mock.patch.object(baton, "ensure_pod_directory") as ensure_dir, \
                mock.patch.object(baton, "read_backends_raw", return_value=raw):
            self.assertEqual(
                baton.session_pod_create_for(cfg, "/dev/a", prepare_directory=False),
                "s-abcd1234")
            ensure_dir.assert_not_called()

    def test_dedicated_coder_workspace_not_deleted(self):
        with mock.patch.object(baton, "session_pod_owner", return_value="s-abcd1234"), \
                mock.patch.object(baton, "session_backend_load", return_value={"ses_test": "s-abcd1234"}), \
                mock.patch.object(baton, "pod_provider", return_value="coder"), \
                mock.patch.object(baton, "pod_delete") as delete:
            baton.session_pod_cleanup("ses_test", "s-abcd1234")
            delete.assert_not_called()

    def test_existing_shared_backend_not_marked(self):
        with mock.patch.object(baton, "load_backends", return_value=CFG), \
                mock.patch.object(baton, "update_backend_entry") as update:
            baton.session_pod_mark("main", "ses_test")
            update.assert_not_called()


class IntelliJLink(unittest.TestCase):
    def setUp(self):
        self.mapping = mock.patch.object(baton, "SESSION_BACKEND", {"ses_test": "s-abcd1234"})
        self.backends = mock.patch.object(baton, "load_backends", return_value=CFG)
        self.coder = mock.patch.object(baton, "coder_workspaces", return_value={"s-abcd1234": WS})
        self.mapping.start()
        self.backends.start()
        self.mock_coder = self.coder.start()
        self.addCleanup(self.mapping.stop)
        self.addCleanup(self.backends.stop)
        self.addCleanup(self.coder.stop)

    def test_exact_workspace_url_without_token_and_no_start(self):
        with mock.patch.object(baton, "coder_workspace_transition") as trans:
            result = baton.session_intellij_workspace("ses_test")
        self.assertEqual(result, {
            "url": "https://coder.example.com/@owner/s-abcd1234",
            "workspace": "s-abcd1234", "state": "stopped"})
        trans.assert_not_called()

    def test_unknown_session_does_not_use_default(self):
        with mock.patch.object(baton, "session_backend_load", return_value={}):
            with self.assertRaises(baton.RelayError):
                baton.session_intellij_workspace("ses_unknown")
        self.mock_coder.assert_not_called()

    def test_authenticated_http_route(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
        server.directory = "/dev"
        server.token = "test-token"
        server.require_email = ""
        server.oidc = None
        server.cors = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_address[1]}/sessions/ses_test/intellij"
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url, timeout=3)
            self.assertEqual(error.exception.code, 401)
            self.mock_coder.assert_not_called()
            request = urllib.request.Request(url, headers={"X-Prompt-Token": "test-token"})
            with urllib.request.urlopen(request, timeout=3) as response:
                data = json.load(response)
            self.assertEqual(data["url"], "https://coder.example.com/@owner/s-abcd1234")
            self.assertNotIn("token", data)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    def test_owner_and_workspace_id_mismatch_denied(self):
        for override in ({"owner_name": "other"}, {"id": "different"}):
            self.mock_coder.return_value = {"s-abcd1234": dict(WS, **override)}
            with self.assertRaises(baton.RelayError) as err:
                baton.session_intellij_workspace("ses_test")
            self.assertEqual(err.exception.status, 409)


if __name__ == "__main__":
    unittest.main()
