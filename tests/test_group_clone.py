"""グループ用フォルダ(~/dev/one など)を開いたとき、直下のリポジトリを裏で clone する。"""
import importlib.machinery
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
loader = importlib.machinery.SourceFileLoader("baton_group", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_group", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

G = "/home/kigawa/dev/one"
TABLE = {
    G + "/RpgCore": {"remote": "origin", "url": "https://github.com/o/RpgCore.git", "branch": "main"},
    G + "/OneServerMc1": {"remote": "github", "url": "https://github.com/o/OneServerMc1.git"},
    G + "/RpgCore-wt-x": {"remote": "origin", "url": "https://github.com/o/RpgCore.git"},
    G + "/bad": {"remote": "origin", "url": "https://u:p@github.com/o/bad.git"},
    G + "/sub/deep": {"remote": "origin", "url": "https://github.com/o/deep.git"},
    "/home/kigawa/dev/x/y": {"remote": "origin", "url": "https://github.com/o/y.git"},
}


class GroupCloneTest(unittest.TestCase):
    def setUp(self):
        baton._CLONE_TRIED.clear()
        self.p = mock.patch.object(baton, "clone_table", return_value=TABLE)
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_plans_are_direct_children_without_worktrees_or_credentials(self):
        plans = baton.group_clone_plans(G)
        self.assertEqual([c for c, _, _ in plans], [G + "/OneServerMc1", G + "/RpgCore"])
        self.assertEqual(plans[0][1:], ("github", "https://github.com/o/OneServerMc1.git"))

    def test_not_a_group(self):
        self.assertEqual(baton.group_clone_plans(G + "/RpgCore"), [])   # リポジトリ自身
        self.assertEqual(baton.group_clone_plans("/home/kigawa/dev"), [])
        self.assertEqual(baton.group_clone_plans("/etc"), [])
        self.assertEqual(baton.group_clone_plans(G + "/zzz"), [])

    def test_ensure_runs_group_script_and_throttles(self):
        with mock.patch.object(baton, "clone_plan_for", return_value=None), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertTrue(baton.ensure_pod_directory("misc", G))
            self.assertFalse(baton.ensure_pod_directory("misc", G))
        args = run.call_args[0][0]
        self.assertEqual(args[:3], ["exec", "deploy/" + baton.pod_full_of("misc"), "--"])
        self.assertIn(G, args)
        self.assertIn(G + "/RpgCore", args)
        self.assertNotIn(G + "/RpgCore-wt-x", args)

    def test_no_group_returns_false_without_kubectl(self):
        with mock.patch.object(baton, "clone_plan_for", return_value=None), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertFalse(baton.ensure_pod_directory("misc", "/home/kigawa/dev/none"))
        run.assert_not_called()

    def test_kubectl_failure_returns_false(self):
        with mock.patch.object(baton, "clone_plan_for", return_value=None), \
             mock.patch.object(baton, "kubectl_run", side_effect=baton.RelayError("x", 502)):
            self.assertFalse(baton.ensure_pod_directory("misc", G))

    def test_script_really_clones_missing_and_skips_existing(self):
        """実際に sh で実行する。ローカルの bare リポジトリを clone 元にする。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            src = tmp / "src.git"
            subprocess.run(["git", "init", "-q", "--bare", str(src)], check=True)
            work = tmp / "w"
            subprocess.run(["git", "clone", "-q", str(src), str(work)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "--allow-empty", "-m", "i"], check=True)
            subprocess.run(["git", "-C", str(work), "push", "-q", "origin", "HEAD:refs/heads/main"], check=True)
            grp = tmp / "grp"
            (grp / "have").mkdir(parents=True)
            captured = {}
            def fake(args, timeout=0):
                captured["args"] = args
            plans = [(str(grp / "a"), "origin", str(src)), (str(grp / "have"), "origin", str(src)),
                     (str(grp / "bad"), "origin", str(tmp / "nope.git"))]
            with mock.patch.object(baton, "kubectl_run", side_effect=fake):
                baton.ensure_group_directory("misc", grp, plans)
            a = captured["args"]
            # a = [exec, deploy/x, --, sh, -c, <script>, sh, <args...>]
            subprocess.run(["sh", "-c"] + a[5:], check=True, timeout=30,
                           stdin=subprocess.DEVNULL)
            import time
            for _ in range(50):
                if (grp / "a" / ".git").exists():
                    break
                time.sleep(0.1)
            time.sleep(1.0)
            self.assertTrue((grp / "a" / ".git").exists())
            self.assertFalse((grp / "have" / ".git").exists())   # 既存は触らない
            self.assertFalse((grp / "bad").exists())             # 失敗の残りは消す


if __name__ == "__main__":
    unittest.main()
