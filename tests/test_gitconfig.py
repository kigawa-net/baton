"""git の識別情報（v0.10.362）。

- baton.json の git_name / git_email（全体・ホストと各 pod に反映）
- ~/.config/baton/git-projects.json（プロジェクト別の上書き）
- pod の bootstrap（~/.gitconfig の symlink と git-projects.tsv の適用）
"""
import importlib.machinery
import importlib.util
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class GitIniTest(unittest.TestCase):
    def test_ini_with_both(self):
        raw = baton.git_config_ini("Kigawa Taro", "k@example.com")
        self.assertIn("[user]", raw)
        self.assertIn("name = Kigawa Taro", raw)
        self.assertIn("email = k@example.com", raw)

    def test_ini_email_only_and_empty(self):
        self.assertIn("email = k@example.com", baton.git_config_ini("", "k@example.com"))
        self.assertNotIn("name", baton.git_config_ini("", "k@example.com"))
        self.assertIsNone(baton.git_config_ini("", ""))
        self.assertIsNone(baton.git_config_ini(None, None))


class ValidateGitKeysTest(unittest.TestCase):
    def test_accepts(self):
        data = baton.validate_config_update(
            {"git_name": " Kigawa Taro ", "git_email": " k@example.com "})
        self.assertEqual(data["git_name"], "Kigawa Taro")
        self.assertEqual(data["git_email"], "k@example.com")
        # 空文字は解除
        self.assertEqual(baton.validate_config_update({"git_email": ""}),
                         {"git_email": ""})

    def test_rejects(self):
        cases = [
            {"git_name": 123},
            {"git_email": "not-an-email"},
            {"git_email": "a" * 400 + "@x"},
            {"git_name": "a" * 300},
        ]
        for body in cases:
            with self.assertRaises(baton.RelayError, msg=str(body)):
                baton.validate_config_update(body)

    def test_sanitize_passes_through(self):
        out = baton.sanitize_config({"git_name": "T", "git_email": "t@t", "port": 1})
        self.assertEqual(out, {"git_name": "T", "git_email": "t@t", "port": 1})


class GitProjectsFileTest(unittest.TestCase):
    def test_normalize_sorts_and_skips(self):
        raw = (
            '{"projects": ['
            '{"directory": "/b/proj", "name": "B", "email": "b@x"},'
            '{"directory": "relative", "name": "bad"},'
            '{"directory": "/", "name": "root"},'
            '{"directory": "/a/proj/", "email": "a@x"},'
            '"junk"]}'
        )
        self.assertEqual(baton.normalize_git_projects(raw), [
            {"directory": "/a/proj", "name": "", "email": "a@x"},
            {"directory": "/b/proj", "name": "B", "email": "b@x"},
        ])
        self.assertEqual(baton.normalize_git_projects("not json"), [])

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "git-projects.json"
            with mock.patch.object(baton, "GIT_PROJECTS_FILE", path):
                baton.save_git_projects(
                    [{"directory": "/x/y", "name": "N", "email": "n@x"}])
                self.assertEqual(baton.load_git_projects(),
                                 [{"directory": "/x/y", "name": "N", "email": "n@x"}])

    def test_validate_body(self):
        got = baton.validate_git_project_body(
            {"directory": "/x/y/", "name": " N ", "email": " n@x "})
        self.assertEqual(got, {"directory": "/x/y", "name": "N", "email": "n@x"})
        for body in ({"directory": "/"}, {"directory": "rel"},
                     {"email": "bad"}, {"name": "a" * 300}, "junk"):
            with self.assertRaises(baton.RelayError, msg=str(body)):
                baton.validate_git_project_body(body)


class GitProjectsTsvTest(unittest.TestCase):
    def test_lines(self):
        raw = baton.git_projects_tsv([
            {"directory": "/a b", "name": "Kigawa Taro", "email": "k@x"},
            {"directory": "/bad", "name": "has\ttab", "email": ""},
            {"directory": "", "name": "x", "email": ""},
        ])
        self.assertEqual(raw, "/a b\tKigawa Taro\tk@x\n")

    def test_empty(self):
        self.assertEqual(baton.git_projects_tsv([]), "")
        self.assertEqual(baton.git_projects_tsv([{"directory": "/x"}]), "")


class BootstrapCommandTest(unittest.TestCase):
    def test_contains_gitconfig_and_tsv(self):
        script = baton._pod_bootstrap_command("docs")[2]
        self.assertIn("/data/opencode/state/pods/docs/gitconfig", script)
        self.assertIn("ln -sfn", script)
        self.assertIn("/home/kigawa/.gitconfig", script)
        self.assertIn("git-projects.tsv", script)
        self.assertIn("read -r d n e", script)

    def test_parses_with_dash(self):
        script = baton._pod_bootstrap_command("docs")[2]
        proc = subprocess.run(["sh", "-n"], input=script,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class UpdateGitGlobalTest(unittest.TestCase):
    def test_saves_and_applies(self):
        saved = {}
        applied = []
        with mock.patch.object(baton, "load_config", return_value={"port": 8788}), \
                mock.patch.object(baton, "save_config_file",
                                  side_effect=lambda data: saved.update(data)), \
                mock.patch.object(baton, "apply_git_everywhere",
                                  side_effect=lambda name, email: applied.append((name, email))):
            res = baton.update_git_global({"name": "T", "email": "t@t"})
        self.assertEqual(saved, {"port": 8788, "git_name": "T", "git_email": "t@t"})
        self.assertEqual(applied, [("T", "t@t")])
        self.assertTrue(res["ok"])

    def test_empty_clears(self):
        saved = {}
        with mock.patch.object(baton, "load_config",
                               return_value={"git_name": "T", "git_email": "t@t"}), \
                mock.patch.object(baton, "save_config_file",
                                  side_effect=lambda data: saved.update(data)), \
                mock.patch.object(baton, "apply_git_everywhere",
                                  side_effect=lambda name, email: []):
            res = baton.update_git_global({"git_name": ""})
        self.assertEqual(saved, {"git_name": "", "git_email": "t@t"})
        self.assertEqual(res["global"], {"name": "", "email": "t@t"})

    def test_requires_something(self):
        with self.assertRaises(baton.RelayError):
            baton.update_git_global({})


class ApplyHostGitTest(unittest.TestCase):
    def test_sets_and_unsets(self):
        calls = []

        def fake_git(args, cwd=None, timeout=15):
            calls.append(list(args))
            return True

        with mock.patch.object(baton, "_run_git", side_effect=fake_git), \
                mock.patch.object(baton, "host_git_value",
                                  side_effect=lambda key: "old" if key == "name" else ""):
            warnings = baton.apply_host_git("T", "")
        self.assertEqual(warnings, [])
        self.assertIn(["config", "--global", "user.name", "T"], calls)
        self.assertIn(["config", "--global", "--unset-all", "user.email"], calls)

    def test_reports_failure(self):
        with mock.patch.object(baton, "_run_git", return_value=False), \
                mock.patch.object(baton, "host_git_value", return_value=""):
            warnings = baton.apply_host_git("T", "t@t")
        self.assertEqual(len(warnings), 2)


class ApplyPodGitTest(unittest.TestCase):
    def test_running_pod_execs(self):
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            with mock.patch.object(baton, "POD_PASSWORD_BASE", base), \
                    mock.patch.object(baton, "_pod_is_running", return_value=True), \
                    mock.patch.object(baton, "kubectl_run",
                                      side_effect=lambda args, **kw:
                                      calls.append(args) or "ok"):
                warning = baton.apply_pod_git_global("docs", "T", "t@t")
            self.assertIsNone(warning)
            ini = (base / "docs/gitconfig").read_text(encoding="utf-8")
            self.assertIn("name = T", ini)
            self.assertIn("email = t@t", ini)
        self.assertEqual(len(calls), 1)
        script = calls[0][-1]
        self.assertIn("git config --global user.name T", script)
        self.assertIn("git config --global user.email t@t", script)

    def test_stopped_pod_only_writes_file(self):
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            with mock.patch.object(baton, "POD_PASSWORD_BASE", base), \
                    mock.patch.object(baton, "_pod_is_running", return_value=False), \
                    mock.patch.object(baton, "kubectl_run",
                                      side_effect=lambda args, **kw:
                                      calls.append(args) or "ok"):
                self.assertIsNone(baton.apply_pod_git_global("docs", "", ""))
            self.assertFalse((base / "docs/gitconfig").exists())
        self.assertEqual(calls, [])

    def test_exec_failure_is_warning(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(baton, "POD_PASSWORD_BASE", pathlib.Path(directory)), \
                mock.patch.object(baton, "_pod_is_running", return_value=True), \
                mock.patch.object(baton, "kubectl_run",
                                  side_effect=baton.RelayError("boom", 502)):
            warning = baton.apply_pod_git_global("docs", "T", "t@t")
        self.assertIn("次回起動時に反映", warning)


class GitProjectApplyTest(unittest.TestCase):
    def _backends(self):
        return {"default": "main", "order": ["main", "docs", "baton"],
                "backends": {"main": {"name": "main"},
                             "docs": {"name": "docs",
                                      "directories": ["/home/kigawa/dev/docs"]},
                             "baton": {"name": "baton"}}}

    def test_matches_directory(self):
        with mock.patch.object(baton, "load_backends", return_value=self._backends()):
            self.assertTrue(baton.pod_matches_directory(
                "docs", "/home/kigawa/dev/docs/sub"))
            self.assertFalse(baton.pod_matches_directory(
                "baton", "/home/kigawa/dev/docs/sub"))
            self.assertFalse(baton.pod_matches_directory(
                "docs", "/home/kigawa/dev/other"))

    def test_applies_to_matching_running_pods_only(self):
        execs = []
        pods = {"pods": [
            {"short": "main", "running": 1},
            {"short": "docs", "running": 1},
            {"short": "baton", "running": 1},
        ]}
        entry = {"directory": "/home/kigawa/dev/docs/definitely-missing-xyz",
                 "name": "N", "email": "n@x"}
        with mock.patch.object(baton, "pods_list", return_value=pods), \
                mock.patch.object(baton, "load_backends",
                                  return_value=self._backends()), \
                mock.patch.object(baton, "_pod_exec_sh",
                                  side_effect=lambda short, script, **kw:
                                  execs.append((short, script)) or "ok"):
            warnings = baton.apply_git_project_entry(entry, [entry])
        self.assertEqual(warnings, [])
        self.assertEqual([short for short, _ in execs], ["docs"])
        self.assertIn("user.name N", execs[0][1])
        self.assertIn("user.email n@x", execs[0][1])

    def test_skips_non_repo_host_dir(self):
        pods = {"pods": []}
        with tempfile.TemporaryDirectory() as directory:
            entry = {"directory": directory, "name": "N", "email": "n@x"}
            with mock.patch.object(baton, "pods_list", return_value=pods), \
                    mock.patch.object(baton, "_run_git") as git_mock:
                warnings = baton.apply_git_project_entry(entry, [entry])
            self.assertEqual(warnings, [])
            git_mock.assert_not_called()

    def test_writes_real_repo(self):
        pods = {"pods": []}
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["git", "-C", directory, "init"], capture_output=True)
            entry = {"directory": directory, "name": "N", "email": "n@x"}
            with mock.patch.object(baton, "pods_list", return_value=pods):
                warnings = baton.apply_git_project_entry(entry, [entry])
            self.assertEqual(warnings, [])
            for key, want in (("user.name", "N"), ("user.email", "n@x")):
                got = subprocess.run(["git", "-C", directory, "config", "--local", key],
                                     capture_output=True, text=True).stdout.strip()
                self.assertEqual(got, want)

    def test_unsets_when_empty(self):
        execs = []
        pods = {"pods": [{"short": "docs", "running": 1}]}
        entry = {"directory": "/home/kigawa/dev/docs/definitely-missing-xyz",
                 "name": "", "email": ""}
        with mock.patch.object(baton, "pods_list", return_value=pods), \
                mock.patch.object(baton, "load_backends",
                                  return_value=self._backends()), \
                mock.patch.object(baton, "_pod_exec_sh",
                                  side_effect=lambda short, script, **kw:
                                  execs.append(script) or "ok"):
            baton.apply_git_project_entry(entry, [])
        self.assertEqual(len(execs), 1)
        self.assertIn("--unset-all", execs[0])


class UpsertGitProjectTest(unittest.TestCase):
    def setUp(self):
        self.items = []

    def test_upsert_and_apply(self):
        applied = []
        with mock.patch.object(baton, "load_git_projects", return_value=list(self.items)), \
                mock.patch.object(baton, "save_git_projects",
                                  side_effect=lambda items: setattr(self, "items", items)), \
                mock.patch.object(baton, "apply_git_project_entry",
                                  side_effect=lambda entry, items:
                                  applied.append(entry) or []), \
                mock.patch.object(baton, "sync_pod_git_files", return_value=None):
            res = baton.upsert_git_project(
                {"directory": "/x/y", "name": "N", "email": "n@x"})
            self.assertTrue(res["ok"])
            self.assertEqual(applied, [{"directory": "/x/y", "name": "N",
                                        "email": "n@x"}])
            # 更新は上書き
            baton.upsert_git_project({"directory": "/x/y", "email": "new@x"})
        self.assertEqual(self.items, [{"directory": "/x/y", "name": "",
                                       "email": "new@x"}])
        self.assertEqual(len(applied), 2)

    def test_remove_with_empty_values(self):
        with mock.patch.object(baton, "load_git_projects",
                               return_value=[{"directory": "/x/y", "name": "N",
                                              "email": "n@x"}]), \
                mock.patch.object(baton, "save_git_projects",
                                  side_effect=lambda items: setattr(self, "items", items)), \
                mock.patch.object(baton, "apply_git_project_entry", return_value=[]), \
                mock.patch.object(baton, "sync_pod_git_files", return_value=None):
            res = baton.upsert_git_project({"directory": "/x/y", "name": "", "email": ""})
            self.assertTrue(res["removed"])
            self.assertEqual(self.items, [])
            with self.assertRaises(baton.RelayError):
                baton.upsert_git_project({"directory": "/missing", "name": "",
                                          "email": ""})


class DeleteGitProjectTest(unittest.TestCase):
    def test_delete(self):
        saved = {}
        with mock.patch.object(baton, "load_git_projects",
                               return_value=[{"directory": "/x/y", "name": "N",
                                              "email": "n@x"}]), \
                mock.patch.object(baton, "save_git_projects",
                                  side_effect=lambda items: saved.update(
                                      {"items": items})), \
                mock.patch.object(baton, "apply_git_project_entry", return_value=[]), \
                mock.patch.object(baton, "sync_pod_git_files", return_value=None):
            res = baton.delete_git_project("/x/y")
            self.assertTrue(res["ok"])
            self.assertEqual(saved["items"], [])
            with self.assertRaises(baton.RelayError):
                baton.delete_git_project("/not/there")
            with self.assertRaises(baton.RelayError):
                baton.delete_git_project("")


class SeedAndBootstrapTest(unittest.TestCase):
    def test_ensure_pod_git_seed(self):
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            with mock.patch.object(baton, "POD_PASSWORD_BASE", base), \
                    mock.patch.object(baton, "load_config",
                                      return_value={"git_name": "T",
                                                    "git_email": "t@t"}), \
                    mock.patch.object(baton, "load_git_projects",
                                      return_value=[{"directory": "/x/y",
                                                     "name": "N", "email": "n@x"}]):
                baton.ensure_pod_git_seed("docs")
            ini = (base / "docs/gitconfig").read_text(encoding="utf-8")
            self.assertIn("name = T", ini)
            tsv = (base / "docs/git-projects.tsv").read_text(encoding="utf-8")
            self.assertEqual(tsv, "/x/y\tN\tn@x\n")

    def test_ensure_pod_git_seed_clears_when_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            old = base / "docs/gitconfig"
            old.parent.mkdir(parents=True)
            old.write_text("[user]\n\tname = old\n", encoding="utf-8")
            with mock.patch.object(baton, "POD_PASSWORD_BASE", base), \
                    mock.patch.object(baton, "load_config", return_value={}), \
                    mock.patch.object(baton, "load_git_projects", return_value=[]):
                baton.ensure_pod_git_seed("docs")
            self.assertFalse(old.exists())

    def test_ensure_pod_bootstrap_updates_stale_command(self):
        deploy = {"spec": {"template": {"spec": {"containers": [
            {"name": "opencode", "command": ["sh", "-c", "old"]}]}}}}
        patched = []
        with mock.patch.object(baton, "kubectl_get",
                               side_effect=lambda kind, name: deploy), \
                mock.patch.object(baton, "kubectl_patch",
                                  side_effect=lambda kind, name, p:
                                  patched.append((kind, name, p)) or "patched"):
            warning = baton.ensure_pod_bootstrap("docs")
        self.assertIsNone(warning)
        self.assertEqual(patched, [("deploy", baton.pod_full_of("docs"),
                                    {"spec": {"template": {"spec": {"containers": [
                                        {"name": "opencode",
                                         "command": baton._pod_bootstrap_command("docs")}]}}}})])

    def test_ensure_pod_bootstrap_skips_when_current(self):
        calls = []
        deploy = {"spec": {"template": {"spec": {"containers": [
            {"name": "opencode",
             "command": baton._pod_bootstrap_command("docs")}]}}}}
        with mock.patch.object(baton, "kubectl_get",
                               side_effect=lambda kind, name: deploy), \
                mock.patch.object(baton, "kubectl_patch",
                                  side_effect=lambda *a, **kw: calls.append(a)):
            self.assertIsNone(baton.ensure_pod_bootstrap("docs"))
        self.assertEqual(calls, [])

    def test_ensure_pod_bootstrap_reports_patch_failure(self):
        deploy = {"spec": {"template": {"spec": {"containers": [
            {"name": "opencode", "command": ["sh", "-c", "old"]}]}}}}
        with mock.patch.object(baton, "kubectl_get",
                               side_effect=lambda kind, name: deploy), \
                mock.patch.object(baton, "kubectl_patch",
                                  side_effect=baton.RelayError("boom", 502)):
            warning = baton.ensure_pod_bootstrap("docs")
        self.assertIn("bootstrap を更新できません", warning)

    def test_ensure_pod_bootstrap_missing_deploy(self):
        with mock.patch.object(baton, "kubectl_get", return_value=None):
            self.assertIsNone(baton.ensure_pod_bootstrap("docs"))


class PodSeedWiringTest(unittest.TestCase):
    def test_pod_seed_refreshes_git_files(self):
        # pod_seed が seed 前に git ファイルを最新化すること（v0.10.362）。
        source = (ROOT / "baton").read_text(encoding="utf-8")
        start = source.index("def pod_seed(")
        body = source[start:source.index("\ndef ", start + 10)]
        self.assertIn("ensure_pod_git_seed(short)", body)
        self.assertIn("ensure_pod_bootstrap(short)", body)
        # seed_state_files より前に呼ぶ（seed に乗せるため）。
        self.assertLess(body.index("ensure_pod_git_seed(short)"),
                        body.index("seed_state_files(short)"))

    def test_routes_exist(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn('path == "/git":', source)
        self.assertIn('path == "/git/project":', source)


if __name__ == "__main__":
    unittest.main()
