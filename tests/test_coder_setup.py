"""Coder 実運用の設定雛形（テンプレート・Dockerfile・設定例）と workspace seed。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_coder_setup", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_coder_setup", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

TEMPLATE = (ROOT / "examples/coder/baton-workspace/main.tf").read_text(encoding="utf-8")
CONFIG = json.loads((ROOT / "examples/coder/baton-coder.example.json").read_text(encoding="utf-8"))
README = (ROOT / "examples/coder/README.md").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")


def _param_block(name):
    match = re.search(
        r'data\s+"coder_parameter"\s+"' + re.escape(name) + r'"\s*\{(.*?)\n\}',
        TEMPLATE, re.S)
    return match.group(1) if match else ""


class CoderTemplateTest(unittest.TestCase):
    def test_parameters_match_baton_config(self):
        for key in ("passwordParameter", "folderParameter"):
            name = CONFIG["coder"][key]
            self.assertRegex(TEMPLATE, r'data\s+"coder_parameter"\s+'
                             r'"[a-z_]+"\s*\{[^}]*name\s*=\s*"' + re.escape(name) + '"',
                             f"{key} のパラメーターがテンプレートにありません")

    def test_password_parameter_is_required(self):
        block = _param_block("opencode_password")
        self.assertIn('name         = "opencode-password"', block)
        self.assertNotIn("default", block)

    def test_opencode_app_and_password(self):
        self.assertIn('slug         = "opencode"', TEMPLATE)
        self.assertIn('url          = "http://localhost:4096"', TEMPLATE)
        self.assertIn('share        = "owner"', TEMPLATE)
        self.assertIn("opencode serve --hostname 0.0.0.0 --port 4096", TEMPLATE)
        self.assertIn("OPENCODE_SERVER_PASSWORD", TEMPLATE)
        self.assertIn("data.coder_parameter.opencode_password.value", TEMPLATE)
        # opencode-backend と同じ版・sha256。
        self.assertEqual(CONFIG["coder"]["app"], "opencode")
        self.assertIn('default = "2.5.1"', TEMPLATE)
        self.assertIn(
            "44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def",
            TEMPLATE)

    def test_jetbrains_toolbox_module(self):
        self.assertIn('source   = "registry.coder.com/coder/jetbrains/coder"', TEMPLATE)
        self.assertIn("folder   = data.coder_parameter.project_directory.value", TEMPLATE)
        self.assertIn('default  = ["IU"]', TEMPLATE)

    def test_persistent_volumes_and_layout(self):
        self.assertIn('storage_class_name = var.workspace_storage_class', TEMPLATE)
        self.assertIn('default = "rook-ceph-rbd"', TEMPLATE)
        self.assertIn('default = "rook-ceph-rbd-ssd"', TEMPLATE)
        self.assertIn('mount_path = "/home/kigawa"', TEMPLATE)
        self.assertIn('mount_path = "/data/opencode"', TEMPLATE)
        self.assertIn("ln -sfn /data/opencode/config /home/kigawa/.config/opencode", TEMPLATE)
        self.assertIn("ln -sfn /data/opencode/state /home/kigawa/.local/state/opencode", TEMPLATE)
        self.assertIn("/data/opencode/.seeded", TEMPLATE)

    def test_github_credential_helper_uses_seeded_gh_hosts(self):
        self.assertIn("git-credential-gh", TEMPLATE)
        self.assertIn("credential.https://github.com.helper", TEMPLATE)
        self.assertIn("credential.https://gist.github.com.helper", TEMPLATE)
        self.assertIn("/data/opencode/config/gh/hosts.yml", TEMPLATE)

    def test_pvc_defaults_are_small_for_multiple_workspaces(self):
        workspace = _param_block("workspace_disk_size")
        data = _param_block("data_disk_size")
        self.assertIn('default      = "20"', workspace)
        self.assertIn('default      = "2"', data)

    def test_startup_fails_closed_without_seed(self):
        self.assertIn('if [ "$i" -ge 30 ]; then', TEMPLATE)
        self.assertIn("OpenCode seed marker not found", TEMPLATE)
        self.assertIn("exit 1", TEMPLATE)
        self.assertNotIn("&& [ \"$i\" -lt 30 ]", TEMPLATE)
        # pgrep -f は script 自身に一致して OpenCode を起動し損ねる。
        self.assertIn("pgrep -x opencode", TEMPLATE)
        self.assertNotIn('pgrep -f "', TEMPLATE)
        self.assertNotIn('pkill -f "', TEMPLATE)

    def test_config_example_loads_with_baton(self):
        with mock.patch.object(baton, "load_config", return_value=CONFIG), \
                mock.patch.dict(baton.os.environ, {}, clear=True):
            settings = baton.coder_settings()
            self.assertEqual(settings["url"], "https://coder.kigawa.net")
            self.assertEqual(settings["user"], "kigawa")
            self.assertEqual(settings["template"], "baton")
            self.assertEqual(settings["app"], "opencode")
            self.assertEqual(settings["passwordParameter"], "opencode-password")
            self.assertEqual(settings["folderParameter"], "project-directory")
            self.assertEqual(baton.session_pod_provider(), "coder")

    def test_readme_has_setup_and_inactivity_policy(self):
        self.assertIn("coder templates push baton", README)
        self.assertIn("--default-ttl 24h", README)
        self.assertIn("--activity-bump 1h", README)
        self.assertIn('name: "coder-token"', README)
        self.assertNotIn("token\"", CONFIG["coder"])

    def test_dockerfile_installs_pinned_coder_cli(self):
        self.assertIn("ARG CODER_VERSION=v2.40.3", DOCKERFILE)
        self.assertIn("coder_${CODER_VERSION#v}_linux_${arch}.tar.gz", DOCKERFILE)
        self.assertIn("coder_${CODER_VERSION#v}_checksums.txt", DOCKERFILE)
        self.assertIn("sha256sum -c -", DOCKERFILE)
        self.assertIn("/usr/local/bin/coder", DOCKERFILE)
        self.assertIn(" gh \\", DOCKERFILE)  # 既存の gh 導入は残す


class CoderSeedTest(unittest.TestCase):
    def test_seed_extracts_tar_and_auth_into_data_volume(self):
        calls = []

        def fake_ssh(short, script, args=(), timeout=120, input_data=None, settings=None):
            calls.append((short, script, list(args), input_data, settings))
            return ""

        with mock.patch.object(baton, "ensure_pod_git_seed"), \
                mock.patch.object(baton, "seed_config_files",
                                  return_value=[("config/opencode.json", b"{}", 0o644)]), \
                mock.patch.object(baton, "seed_state_files",
                                  return_value=[("state/pods/s-abcdef12/secrets/x", b"v", 0o600)]), \
                mock.patch.object(baton, "seed_auth_file", return_value=b'{"a":1}'), \
                mock.patch.object(baton, "_coder_ssh_run", side_effect=fake_ssh):
            warnings = baton.coder_seed("s-abcdef12", settings={"url": "https://c"})
        self.assertEqual(warnings, [])
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0][0], "s-abcdef12")
        self.assertEqual(calls[0][2], ["/data/opencode/state/pods/s-abcdef12"])
        self.assertIn(b"config/opencode.json", calls[0][3])
        self.assertNotIn(".seeded", calls[0][1])
        self.assertIn(".gitconfig", calls[0][1])
        self.assertEqual(calls[0][4], {"url": "https://c"})
        self.assertEqual(calls[1][3], b'{"a":1}')
        self.assertIn("auth.json", calls[1][1])
        self.assertIn("chmod 600", calls[1][1])
        self.assertIn("/data/opencode/.seeded", calls[2][1])
        self.assertIn("start-opencode.sh", calls[2][1])
        self.assertEqual(calls[2][2][1], "require-auth")
        self.assertEqual(calls[2][4], {"url": "https://c"})

    def test_seed_finalize_without_auth_does_not_require_auth_file(self):
        calls = []

        def fake_ssh(short, script, args=(), timeout=120, input_data=None, settings=None):
            calls.append((short, script, list(args), input_data, settings))
            return ""

        with mock.patch.object(baton, "ensure_pod_git_seed"), \
                mock.patch.object(baton, "seed_config_files", return_value=[]), \
                mock.patch.object(baton, "seed_state_files", return_value=[]), \
                mock.patch.object(baton, "seed_auth_file", return_value=None), \
                mock.patch.object(baton, "_coder_ssh_run", side_effect=fake_ssh):
            warnings = baton.coder_seed("s-abcdef12", settings={"url": "https://c"})
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][2][1], "")
        self.assertEqual(len(warnings), 1)

    def test_seed_rejects_main_and_bad_name(self):
        for name in ("main", "../x", ""):
            with self.assertRaises(baton.RelayError):
                baton.coder_seed(name)

    def test_pod_create_coder_runs_seed_and_reports_failure(self):
        ws = {"id": "ws-1", "name": "kodel", "owner_name": "kigawa",
              "latest_build": {"transition": "start", "status": "succeeded",
                               "template_version_id": "tv-1"}}
        with mock.patch.object(baton, "read_backends_raw", return_value=None), \
                mock.patch.object(baton, "ensure_pod_password"), \
                mock.patch.object(baton, "_read_pod_password", return_value="pw"), \
                mock.patch.object(baton, "coder_workspace_create", return_value=ws), \
                mock.patch.object(baton, "coder_app_url",
                                  return_value="https://c/@kigawa/kodel/apps/opencode"), \
                mock.patch.object(baton, "_coder_register_backend", return_value=None), \
                mock.patch.object(baton, "coder_seed",
                                  side_effect=baton.RelayError("seed failed", 502)) as seed, \
                mock.patch.object(baton, "pods_invalidate"):
            with mock.patch.object(baton, "coder_settings",
                                   return_value={"url": "https://c", "token": "t",
                                                 "user": "kigawa", "template": "baton",
                                                 "app": "opencode", "parameters": {}}):
                result = baton.pod_create_coder("kodel", wait_ready_s=0,
                                                wait_password_s=0)
        seed.assert_called_once()
        self.assertIn("seed に失敗しました", " ".join(result["warnings"]))


if __name__ == "__main__":
    unittest.main()
