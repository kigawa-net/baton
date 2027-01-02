"""git リポジトリを指定してプロジェクトを作成する（clone してからセッション作成）。"""
import importlib.machinery
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
loader = importlib.machinery.SourceFileLoader("baton_gitproject", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_gitproject", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class GitUrlTest(unittest.TestCase):
    def test_accepts_https_ssh_and_scp_style(self):
        for url in (
            "https://github.com/kigawa-net/baton.git",
            "https://gitlab.example.com/group/sub/repo",
            "ssh://git@github.com/kigawa-net/baton.git",
            "git@github.com:kigawa-net/baton.git",
        ):
            self.assertEqual(baton.normalize_git_repo_url(url), url)

    def test_rejects_unsafe_or_unsupported(self):
        for url in (
            "", "http://github.com/o/r.git", "git://github.com/o/r.git",
            "https://user:pass@github.com/o/r.git", "-oProxyCommand=x",
            "https://github.com/o/r with space.git", "/home/kigawa/dev/r",
            "file:///tmp/r.git",
        ):
            with self.assertRaises(baton.RelayError, msg=url) as ctx:
                baton.normalize_git_repo_url(url)
            self.assertEqual(ctx.exception.status, 400)

    def test_repo_directory_from_url(self):
        base = "/home/kigawa/dev"
        self.assertEqual(baton.git_repo_directory("https://github.com/org/repo.git", base),
                         base + "/org/repo")
        self.assertEqual(baton.git_repo_directory("git@github.com:org/repo.git", base),
                         base + "/org/repo")
        self.assertEqual(baton.git_repo_directory("https://example.com/repo", base),
                         base + "/repo")
        self.assertEqual(baton.git_repo_directory("https://example.com/group/sub/a.git", base),
                         base + "/sub/a")


class LocalCloneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.patch = mock.patch.object(baton, "HOME", self.home)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_target_must_be_under_home_and_empty(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.local_clone_target(self.tmp.name + "/../outside")
        self.assertIn("配下だけ", str(ctx.exception))
        nonempty = self.home / "dev" / "x"
        nonempty.mkdir(parents=True)
        (nonempty / "file").write_text("x")
        with self.assertRaises(baton.RelayError) as ctx:
            baton.local_clone_target(str(nonempty))
        self.assertEqual(ctx.exception.status, 409)
        empty = self.home / "dev" / "empty"
        empty.mkdir(parents=True)
        self.assertEqual(baton.local_clone_target(str(empty)), empty.resolve())

    def test_clone_runs_git_with_safe_args_and_env(self):
        target = self.home / "dev" / "org" / "repo"
        url = "https://github.com/org/repo.git"
        proc = SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        with mock.patch.object(baton.subprocess, "run", return_value=proc) as run:
            out = baton.clone_git_repo_local(str(target), url)
        self.assertEqual(out, str(target.resolve()))
        args = run.call_args.args[0]
        self.assertEqual(args, ["git", "clone", "--quiet", "--", url, str(target.resolve())])
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])

    def test_real_local_clone_creates_parents_and_clones(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "src.git"
            subprocess.run(["git", "init", "-q", "--bare", str(src)], check=True)
            work = tmp / "w"
            subprocess.run(["git", "clone", "-q", str(src), str(work)], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(work), "-c", "user.name=t",
                            "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                            "-m", "init"], check=True)
            subprocess.run(["git", "-C", str(work), "push", "-q", "origin",
                            "HEAD:refs/heads/main"], check=True)
            target = self.home / "dev" / "neworg" / "repo"
            out = baton.clone_git_repo_local(str(target), str(src))
            self.assertEqual(out, str(target.resolve()))
            self.assertTrue((target / ".git").is_dir())

    def test_failed_clone_cleans_partial_and_reports_stderr(self):
        target = self.home / "dev" / "org" / "repo"

        def fail(*args, **kwargs):
            target.mkdir(parents=True)
            (target / "partial").write_text("x")
            return SimpleNamespace(returncode=128, stdout=b"", stderr=b"fatal: repo not found\n")

        with mock.patch.object(baton.subprocess, "run", side_effect=fail):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.clone_git_repo_local(str(target), "https://github.com/org/repo.git")
        self.assertIn("fatal: repo not found", str(ctx.exception))
        self.assertFalse(target.exists())


class RemoteCloneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.patch = mock.patch.object(baton, "HOME", self.home)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_remote_clone_wakes_pod_and_passes_args(self):
        target = str(self.home / "dev" / "org" / "repo")
        url = "https://github.com/org/repo.git"
        with mock.patch.object(baton, "coldstart_is_target", return_value=True), \
             mock.patch.object(baton, "coldstart_wake") as wake, \
             mock.patch.object(baton, "pod_shell_run") as run:
            out = baton.clone_git_repo_remote("misc", target, url)
        self.assertEqual(out, target)
        wake.assert_called_once_with("misc", wait=5)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], "misc")
        self.assertIn("git clone", run.call_args.args[1])
        self.assertEqual(run.call_args.args[2], [url, target])

    def test_remote_clone_maps_existing_directory_error(self):
        target = str(self.home / "dev" / "org" / "repo")
        with mock.patch.object(baton, "coldstart_is_target", return_value=False), \
             mock.patch.object(baton, "pod_shell_run",
                               side_effect=baton.RelayError(
                                   "kubectl 失敗: ディレクトリは空ではありません: x", 502)):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.clone_git_repo_remote("misc", target, "https://github.com/o/r.git")
        self.assertEqual(ctx.exception.status, 409)

    def test_create_directory_in_pod_wakes_and_runs_mkdir(self):
        target = str(self.home / "dev" / "org" / "newproj")
        with mock.patch.object(baton, "coldstart_is_target", return_value=True), \
             mock.patch.object(baton, "coldstart_wake") as wake, \
             mock.patch.object(baton, "pod_shell_run") as run:
            out = baton.create_directory_in_pod("misc", target)
        self.assertEqual(out, target)
        wake.assert_called_once_with("misc", wait=5)
        self.assertEqual(run.call_args.args[0], "misc")
        self.assertIn("mkdir -p", run.call_args.args[1])
        self.assertEqual(run.call_args.args[2], [target])

    def test_create_directory_in_pod_maps_file_error(self):
        target = str(self.home / "dev" / "org" / "newproj")
        with mock.patch.object(baton, "coldstart_is_target", return_value=False), \
             mock.patch.object(baton, "pod_shell_run",
                               side_effect=baton.RelayError(
                                   "kubectl 失敗: ファイルがあります: x", 502)):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.create_directory_in_pod("misc", target)
        self.assertEqual(ctx.exception.status, 400)

    def test_backend_is_remote(self):
        cfg = {"default": "misc", "order": ["misc", "main"],
               "backends": {"misc": {"name": "misc", "url": "http://misc"},
                            "main": {"name": "main"}}}
        with mock.patch.object(baton, "load_backends", return_value=cfg):
            self.assertTrue(baton.backend_is_remote("misc"))
            self.assertFalse(baton.backend_is_remote("main"))
            self.assertFalse(baton.backend_is_remote(None))
        with mock.patch.object(baton, "load_backends", return_value=None):
            self.assertFalse(baton.backend_is_remote("misc"))

    def test_clone_project_repo_uses_remote_only_for_url_backends(self):
        cfg = {"default": "misc", "order": ["misc", "main"],
               "backends": {"misc": {"name": "misc", "url": "http://misc"},
                            "main": {"name": "main"}}}
        with mock.patch.object(baton, "load_backends", return_value=cfg), \
             mock.patch.object(baton, "clone_git_repo_remote", return_value="remote") as remote, \
             mock.patch.object(baton, "clone_git_repo_local", return_value="local") as local:
            self.assertEqual(baton.clone_project_repo(
                "/home/kigawa/dev/o/r", "https://github.com/o/r.git", "misc"), "remote")
            self.assertEqual(baton.clone_project_repo(
                "/home/kigawa/dev/o/r", "https://github.com/o/r.git", "main"), "local")
        remote.assert_called_once()
        local.assert_called_once()

    def test_remote_script_clones_and_rejects_non_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "src.git"
            subprocess.run(["git", "init", "-q", "--bare", str(src)], check=True)
            work = tmp / "w"
            subprocess.run(["git", "clone", "-q", str(src), str(work)], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(work), "-c", "user.name=t",
                            "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                            "-m", "init"], check=True)
            subprocess.run(["git", "-C", str(work), "push", "-q", "origin",
                            "HEAD:refs/heads/main"], check=True)
            dest = tmp / "group" / "repo"
            ok = subprocess.run(
                ["sh", "-c", baton.REMOTE_CLONE_SCRIPT, "sh", str(src), str(dest)],
                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertTrue((dest / ".git").is_dir())
            again = subprocess.run(
                ["sh", "-c", baton.REMOTE_CLONE_SCRIPT, "sh", str(src), str(dest)],
                capture_output=True, text=True)
            self.assertNotEqual(again.returncode, 0)
            self.assertIn("空ではありません", again.stderr)


class CreateSessionRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.patch = mock.patch.object(baton, "HOME", self.home)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def handler(self, directory):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=directory)
        return handler

    def test_git_repo_derives_directory_clones_and_creates_session(self):
        base = str(self.home / "dev")
        os.makedirs(base, exist_ok=True)
        url = "https://github.com/org/repo.git"
        target = base + "/org/repo"

        def fake_clone(directory, repo, backend=None):
            self.assertEqual((directory, repo, backend), (target, url, None))
            Path(directory).mkdir(parents=True)
            return directory

        session = {"id": "ses_new1", "title": "t",
                   "location": {"directory": target}}
        with mock.patch.object(baton, "load_backends", return_value=None), \
             mock.patch.object(baton, "clone_project_repo", side_effect=fake_clone) as clone, \
             mock.patch.object(baton, "oc_request",
                               return_value={"data": session}) as oc:
            result = self.handler(base).create_session_route({"gitRepo": url})
        clone.assert_called_once()
        self.assertEqual(result["directory"], target)
        self.assertEqual(result["session"]["directory"], target)
        self.assertEqual(oc.call_args.args[2]["location"], {"directory": target})

    def test_coder_dedicated_git_repo_skips_preclone_and_clones_once(self):
        base = str(self.home / "dev")
        os.makedirs(base, exist_ok=True)
        url = "https://github.com/org/repo.git"
        target = base + "/org/repo"
        cfg = {"default": "misc", "order": ["misc"],
               "backends": {"misc": {"name": "misc", "url": "http://misc"}}}
        session = {"id": "ses_new5", "title": "t",
                   "location": {"directory": target}}
        with mock.patch.object(baton, "session_pods_enabled", return_value=True), \
             mock.patch.object(baton, "session_pod_provider", return_value="coder"), \
             mock.patch.object(baton, "load_backends", return_value=cfg), \
             mock.patch.object(baton, "remote_clone_target", return_value=target), \
             mock.patch.object(baton, "backend_for_new_session",
                               return_value="s-abcd1234") as bnew, \
             mock.patch.object(baton, "resolve_project_backend",
                               return_value="s-abcd1234"), \
             mock.patch.object(baton, "clone_project_repo",
                               return_value=target) as clone, \
             mock.patch.object(baton, "create_session",
                               return_value=session) as create, \
             mock.patch.object(baton, "session_pod_mark") as mark, \
             mock.patch.object(baton, "assign_directory_backend") as assign:
            result = self.handler(base).create_session_route({"gitRepo": url})
        bnew.assert_called_once_with(cfg, target, prepare_directory=False)
        clone.assert_called_once_with(target, url, "s-abcd1234")
        self.assertEqual(create.call_args.kwargs["backend"], "s-abcd1234")
        mark.assert_called_once_with("s-abcd1234", "ses_new5")
        assign.assert_not_called()
        self.assertEqual(result["directory"], target)
        self.assertEqual(result["session"]["backend"], "s-abcd1234")

    def test_git_repo_with_backend_resolves_and_assigns(self):
        base = str(self.home / "dev")
        os.makedirs(base, exist_ok=True)
        url = "https://github.com/org/repo.git"
        target = base + "/org/repo"
        cfg = {"default": "misc", "order": ["misc"],
               "backends": {"misc": {"name": "misc", "url": "http://misc"}}}

        def fake_clone(directory, repo, backend=None):
            self.assertEqual((directory, repo, backend), (target, url, "misc"))
            Path(directory).mkdir(parents=True)
            return directory

        session = {"id": "ses_new2", "title": "t",
                   "location": {"directory": target}}
        with mock.patch.object(baton, "load_backends", return_value=cfg), \
             mock.patch.object(baton, "clone_project_repo", side_effect=fake_clone), \
             mock.patch.object(baton, "assign_directory_backend") as assign, \
             mock.patch.object(baton, "create_session", return_value=session) as create:
            result = self.handler(base).create_session_route(
                {"gitRepo": url, "backend": "misc"})
        assign.assert_called_once_with(target, "misc")
        self.assertEqual(create.call_args.kwargs["backend"], "misc")
        self.assertEqual(result["session"]["directory"], target)

    def test_create_directory_flag_creates_in_pod_for_pod_backend(self):
        base = str(self.home / "dev")
        os.makedirs(base, exist_ok=True)
        target = base + "/org/newproj"
        cfg = {"default": "misc", "order": ["misc"],
               "backends": {"misc": {"name": "misc", "url": "http://misc"}}}
        session = {"id": "ses_new3", "title": "t",
                   "location": {"directory": target}}
        with mock.patch.object(baton, "load_backends", return_value=cfg), \
             mock.patch.object(baton, "create_directory_in_pod",
                               return_value=target) as in_pod, \
             mock.patch.object(baton, "create_directory") as local_dir, \
             mock.patch.object(baton, "create_session", return_value=session):
            result = self.handler(base).create_session_route(
                {"directory": target, "createDirectory": True})
        in_pod.assert_called_once_with("misc", target)
        local_dir.assert_not_called()
        self.assertFalse(Path(target).exists())
        self.assertEqual(result["directory"], target)

    def test_create_directory_flag_stays_local_without_backends(self):
        base = str(self.home / "dev")
        os.makedirs(base, exist_ok=True)
        target = base + "/org/newproj"
        session = {"id": "ses_new4", "title": "t",
                   "location": {"directory": target}}
        with mock.patch.object(baton, "load_backends", return_value=None), \
             mock.patch.object(baton, "create_directory_in_pod") as in_pod, \
             mock.patch.object(baton, "create_session", return_value=session):
            result = self.handler(base).create_session_route(
                {"directory": target, "createDirectory": True})
        in_pod.assert_not_called()
        self.assertTrue(Path(target).is_dir())
        self.assertEqual(result["directory"], target)

    def test_git_repo_must_be_string(self):
        with self.assertRaises(baton.RelayError) as ctx:
            self.handler(str(self.home)).create_session_route({"gitRepo": ["x"]})
        self.assertEqual(ctx.exception.status, 400)

    def test_resolve_project_backend(self):
        cfg = {"default": "misc", "order": ["misc"],
               "backends": {"misc": {"name": "misc", "url": "http://misc"}}}
        with mock.patch.object(baton, "load_backends", return_value=cfg):
            self.assertEqual(baton.resolve_project_backend("/home/kigawa/dev/o/r"),
                             "misc")
            self.assertEqual(baton.resolve_project_backend("/home/kigawa/dev/o/r", "misc"),
                             "misc")
            with self.assertRaises(baton.RelayError) as ctx:
                baton.resolve_project_backend("/home/kigawa/dev/o/r", "nope")
            self.assertEqual(ctx.exception.status, 404)
        with mock.patch.object(baton, "load_backends", return_value=None):
            self.assertIsNone(baton.resolve_project_backend("/home/kigawa/dev/o/r"))


class GitProjectUiWiringTest(unittest.TestCase):
    def test_project_panel_has_repo_input_and_posts_git_repo(self):
        self.assertIn('id="cfg-newproject-repo"', SOURCE)
        self.assertIn("body.gitRepo = repo;", SOURCE)
        self.assertIn("clone して作成中…", SOURCE)
        self.assertIn('if ($("cfg-newproject-repo")) $("cfg-newproject-repo").value = "";',
                      SOURCE)


if __name__ == "__main__":
    unittest.main()
