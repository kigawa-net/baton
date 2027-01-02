"""scripts/push-coder-template.sh: 古い CI が新しいテンプレートを巻き戻さないこと。"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE = "examples/coder/baton-workspace/main.tf"

# coder CLI の代わり。有効な版の名前を $STATE に持つ。
FAKE = r"""#!/bin/sh
echo "$*" >>"$STATE.log"
case "$*" in
  *"versions list"*)
    printf '[{"TemplateVersion":{"name":"%s"},"active":true}]' "$(cat "$STATE")" ;;
  *"templates push"*) [ -z "${ON_PUSH:-}" ] || sh -c "$ON_PUSH" ;;
  *"versions promote"*) for a; do :; done; printf %s "$a" >"$STATE" ;;
esac
"""


class PushTemplateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = pathlib.Path(tmp.name)
        (self.base / "bin").mkdir()
        fake = self.base / "bin/coder"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        self.state = self.base / "state"
        self.state.write_text("manual-1")
        self.env = {"PATH": f"{self.base}/bin:{os.environ['PATH']}", "HOME": str(self.base),
                    "STATE": str(self.state), "CODER_SESSION_TOKEN": "x",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        self.origin = self.base / "origin"
        (self.origin / TEMPLATE).parent.mkdir(parents=True)
        (self.origin / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/push-coder-template.sh", self.origin / "scripts")
        self._git("init", "-q", "-b", "main")
        self._commit("one")

    def _git(self, *args):
        subprocess.run(["git", *args], cwd=self.origin, env=self.env, check=True,
                       capture_output=True)

    def _commit(self, text):
        (self.origin / TEMPLATE).write_text(text)
        self._git("add", ".")
        self._git("commit", "-qm", text)

    def _clone(self, name):
        target = self.base / name
        subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{self.origin}", str(target)],
                       env=self.env, check=True, capture_output=True)
        return target

    def _run(self, clone, **env):
        proc = subprocess.run(["scripts/push-coder-template.sh"], cwd=clone,
                              env={**self.env, **env}, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def _log(self):
        log = pathlib.Path(f"{self.state}.log")
        return log.read_text() if log.exists() else ""

    def test_registers_once(self):
        clone = self._clone("c")
        self.assertIn("登録しました", self._run(clone))
        self.assertNotEqual(self.state.read_text(), "manual-1")
        self.assertIn("登録済み", self._run(clone))
        self.assertEqual(self._log().count("templates push"), 1)

    def test_late_old_run_does_nothing(self):
        old = self._clone("old")
        self._commit("two")
        self._run(self._clone("new"))
        active = self.state.read_text()
        self.assertIn("登録しません", self._run(old))
        self.assertEqual(self.state.read_text(), active)

    def test_main_moving_during_push_is_not_activated(self):
        on_push = (f"cd {self.origin} && echo two > {TEMPLATE} && git commit -qam two")
        self.assertIn("有効にしません", self._run(self._clone("c"), ON_PUSH=on_push))
        self.assertEqual(self.state.read_text(), "manual-1")

    def test_without_token_does_nothing(self):
        self._run(self._clone("c"), CODER_SESSION_TOKEN="")
        self.assertEqual(self._log(), "")


if __name__ == "__main__":
    unittest.main()
