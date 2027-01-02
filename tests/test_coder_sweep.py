"""残った Coder workspace の片付け（v0.10.625）。"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_coder_sweep", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

NAME = "s-abcdef12"
NOW = baton._coder_time("2027-01-03T12:00:00Z")
OLD = "2027-01-02T10:00:00.123456789Z"
RECENT = "2027-01-03T11:00:00Z"


def backend(**over):
    out = {"name": NAME, "url": "https://c/x", "sessionPod": True,
           "coder": {"workspace": NAME, "workspaceId": "id-1"}}
    out.update(over)
    return out


def workspace(created=OLD, started=OLD, **over):
    out = {"id": "id-1", "name": NAME, "created_at": created,
           "last_used_at": "2027-01-03T12:00:00Z",
           "latest_build": {"created_at": started, "transition": "start",
                            "status": "running", "job": {"status": "succeeded"}}}
    out.update(over)
    return out


class ScriptTest(unittest.TestCase):
    """workspace の中を調べる script を、本物の git と偽の /proc で動かす。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = pathlib.Path(tmp.name)
        self.home = self.base / "home"
        self.proc = self.base / "proc"
        for d in (".config", ".cache", "lost+found", ".vscode-server"):
            (self.home / d).mkdir(parents=True)
        self._proc(1, 0, "coder", "./coder agent")
        self._proc(27, 1, "coder", "./coder agent --no-reap")
        self._proc(120, 1, "opencode", "/home/kigawa/.local/bin/opencode serve")
        self._proc(130, 120, "node", "node mcp-server.js")
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.base),
                    "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C.UTF-8",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

    def _proc(self, pid, ppid, comm, args):
        d = self.proc / str(pid)
        d.mkdir(parents=True)
        (d / "comm").write_text(comm + "\n")
        (d / "status").write_text(f"Name:\t{comm}\nPid:\t{pid}\nPPid:\t{ppid}\n")
        (d / "cmdline").write_bytes(args.replace(" ", "\0").encode() + b"\0")

    def _git(self, *args, cwd=None):
        subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True,
                       capture_output=True)

    def _clone(self, name="dev/org/repo"):
        origin = self.base / "origin"
        if not origin.exists():
            self._git("init", "-q", "-b", "main", str(origin))
            (origin / "a").write_text("a")
            (origin / ".gitignore").write_text(".env\n")
            self._git("add", ".", cwd=origin)
            self._git("commit", "-qm", "a", cwd=origin)
        target = self.home / name
        target.parent.mkdir(parents=True, exist_ok=True)
        self._git("clone", "-q", str(origin), str(target))
        return target

    def _run(self):
        proc = subprocess.run(
            ["/bin/sh", "-c", baton.CODER_SWEEP_SCRIPT, "sh", str(self.home), str(self.proc)],
            env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_empty_workspace_is_clean(self):
        self.assertEqual(self._run(), baton.CODER_SWEEP_OK)

    def test_untouched_clones_are_clean(self):
        self._clone()
        self._clone("dev/org/two words")
        self.assertEqual(self._run(), baton.CODER_SWEEP_OK)

    def test_work_in_a_repo_is_kept(self):
        cases = {
            "untracked": lambda r: (r / "new").write_text("x"),
            "modified": lambda r: (r / "a").write_text("x"),
            "ignored": lambda r: (r / ".env").write_text("x"),
            "nested": lambda r: self._git("init", "-q", str(r / "sub")),
        }
        for label, change in cases.items():
            with self.subTest(label):
                change(self._clone(f"dev/{label}"))
                self.assertIn("コミットしていない変更", self._run())
                subprocess.run(["mv", str(self.home / "dev"), str(self.base / label)], check=True)

    def test_unpushed_commit_branch_and_stash_are_kept(self):
        repo = self._clone()
        self._git("switch", "-qc", "work", cwd=repo)
        self._git("commit", "-q", "--allow-empty", "-m", "b", cwd=repo)
        self._git("switch", "-q", "main", cwd=repo)
        self.assertIn("push していないコミット", self._run())
        self._git("branch", "-D", "work", cwd=repo)
        self.assertEqual(self._run(), baton.CODER_SWEEP_OK)
        (repo / "a").write_text("x")
        self._git("stash", cwd=repo)
        self.assertIn("stash", self._run())

    def test_detached_commit_and_repo_without_remote_are_kept(self):
        repo = self._clone()
        self._git("switch", "-q", "--detach", cwd=repo)
        self._git("commit", "-q", "--allow-empty", "-m", "b", cwd=repo)
        self.assertIn("push していないコミット", self._run())

    def test_broken_repo_is_kept(self):
        broken = self.home / "dev/broken"
        broken.mkdir(parents=True)
        (broken / ".git").write_text("gitdir: /nowhere\n")
        self.assertIn("git で確認できません", self._run())

    def test_files_outside_repos_are_kept(self):
        self._clone()
        (self.home / "dev/memo.txt").write_text("x")
        self.assertIn("リポジトリの外", self._run())
        (self.home / "dev/memo.txt").unlink()
        (self.home / "memo.txt").write_text("x")
        self.assertIn("HOME に作業ファイル", self._run())

    def test_ide_shell_and_waiting_git_are_in_use(self):
        for pid, ppid, comm, args in (
                (300, 27, "bash", "bash -l"),
                (301, 1, "node", "node /home/kigawa/.vscode-server/server.js"),
                (302, 1, "coder", "/tmp/coder.X/coder Username for 'https://github.com':")):
            with self.subTest(args):
                self._proc(pid, ppid, comm, args)
                self.assertIn("使用中のプロセス", self._run())
                subprocess.run(["mv", str(self.proc / str(pid)), str(self.base / str(pid))],
                               check=True)


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.ssh = mock.Mock(return_value=baton.CODER_SWEEP_OK + "\n")
        self.sessions = mock.Mock(return_value={"data": []})
        self.index = {}
        for name, value in (
                ("_coder_ssh_run", self.ssh), ("_oc_request_to", self.sessions),
                ("backend_conn", mock.Mock(return_value=("u", "n", "p"))),
                ("session_backend_load", lambda: self.index)):
            p = mock.patch.object(baton, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _reason(self, b=None, ws=None, name=NAME):
        return baton.coder_sweep_keep_reason(
            name, b or backend(), {NAME: ws or workspace()}, 24, NOW)

    def test_unused_workspace_can_go(self):
        self.assertIsNone(self._reason())

    def test_cheap_checks_keep_without_entering_the_workspace(self):
        stopped = workspace()
        stopped["latest_build"] = dict(stopped["latest_build"], transition="stop",
                                       status="stopped")
        cases = (
            dict(b=backend(sessionPod="ses_x")), dict(b=backend(sessionPod=None)),
            dict(b=backend(coder=None)), dict(b=backend(directories=["/x"])),
            dict(b=backend(coder={"workspace": NAME})), dict(name="kodel"),
            dict(name="t-abcdef12"), dict(ws=workspace(id="other")),
            dict(ws=workspace(created=RECENT)), dict(ws=workspace(started=RECENT)),
            dict(ws=workspace(created="?")), dict(ws=stopped))
        for case in cases:
            with self.subTest(case):
                self.assertTrue(self._reason(**case))
        self.ssh.assert_not_called()

    def test_any_session_keeps(self):
        self.index = {"ses_x": NAME}
        self.assertIn("会話", self._reason())
        self.index = {}
        self.sessions.return_value = {"data": [{"id": "ses_y"}]}
        self.assertEqual(self._reason(), "会話があります")
        self.ssh.assert_not_called()

    def test_unknown_is_kept(self):
        for value in (None, {}, {"data": None}, []):
            self.sessions.return_value = value
            self.assertTrue(self._reason())
        self.sessions.side_effect = baton.RelayError("x", 503)
        self.assertTrue(self._reason())
        self.sessions.side_effect = None
        self.sessions.return_value = {"data": []}
        for out in ("", "stash があります", f"x\n{baton.CODER_SWEEP_OK}"):
            self.ssh.return_value = out
            self.assertTrue(self._reason(), out)
        self.ssh.side_effect = baton.RelayError("x", 502)
        self.assertTrue(self._reason())


class SweepTest(unittest.TestCase):
    def setUp(self):
        self.config = {}
        self.stored = {"default": NAME, "backends": [backend()]}
        self.reason = mock.Mock(return_value=None)
        self.delete = mock.Mock()
        self.unregister = mock.Mock()
        value = {"default": NAME, "order": [NAME], "backends": {NAME: backend()}}
        for name, new in (
                ("load_config", lambda: self.config), ("load_backends", lambda: value),
                ("read_backends_raw", lambda: self.stored),
                ("_backends_value_of",
                 lambda raw: {"backends": {b["name"]: b for b in raw["backends"]}}),
                ("coder_workspaces", mock.Mock(return_value={})),
                ("coder_sweep_keep_reason", self.reason),
                ("coder_workspace_delete", self.delete),
                ("delete_backend_entry", self.unregister),
                ("pods_invalidate", mock.Mock())):
            p = mock.patch.object(baton, name, new)
            p.start()
            self.addCleanup(p.stop)

    def _results(self):
        return [r[1] for r in baton.coder_sweep_once()]

    def _enable(self):
        self.config = {"sessionPods": {"sweep": {"delete": True}}}

    def test_default_only_reports(self):
        for config in ({}, {"sessionPods": {"sweep": {"delete": "true"}}},
                       {"sessionPods": {"sweep": {"delete": 1}}},
                       {"sessionPods": {"sweep": "x"}}):
            self.config = config
            self.assertEqual(self._results(), ["candidate"])
        self.delete.assert_not_called()

    def test_disabled(self):
        self.config = {"sessionPods": {"sweep": {"enabled": False, "delete": True}}}
        self.assertEqual(self._results(), [])

    def test_delete_checks_twice_then_unregisters(self):
        self._enable()
        self.assertEqual(self._results(), ["deleted"])
        self.assertEqual(self.reason.call_count, 2)
        self.delete.assert_called_once_with(NAME)
        self.unregister.assert_called_once_with(NAME)

    def test_used_while_checking_is_kept(self):
        self._enable()
        self.reason.side_effect = [None, "会話があります"]
        self.assertEqual(self._results(), ["keep"])
        self.reason.side_effect = None
        self.stored = {"backends": [backend(sessionPod="ses_new")]}
        self.assertEqual(self._results(), ["keep"])
        self.stored = {"backends": []}
        self.assertEqual(self._results(), ["keep"])
        self.delete.assert_not_called()

    def test_failed_delete_keeps_the_registration(self):
        self._enable()
        self.delete.side_effect = baton.RelayError("permission", 502)
        self.assertEqual(self._results(), ["failed"])
        self.unregister.assert_not_called()

    def test_log_only_when_changed(self):
        baton._CODER_SWEEP_LAST.clear()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            baton.coder_sweep_log([(NAME, "keep", "a")])
            baton.coder_sweep_log([(NAME, "keep", "a")])
            baton.coder_sweep_log([(NAME, "candidate", "b")])
        self.assertEqual(len(err.getvalue().splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
