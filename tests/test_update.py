import datetime
import importlib.machinery
import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class UpdateTest(unittest.TestCase):
    def test_files_differ(self):
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory) / "a"
            b = Path(directory) / "b"
            a.write_text("x", encoding="utf-8")
            b.write_text("x", encoding="utf-8")
            self.assertFalse(baton.files_differ(a, b))
            b.write_text("y", encoding="utf-8")
            self.assertTrue(baton.files_differ(a, b))
            self.assertTrue(baton.files_differ(a, Path(directory) / "missing"))

    def test_should_check_update(self):
        now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
        self.assertFalse(baton.should_check_update(now, 0, now))
        self.assertFalse(baton.should_check_update(now, -5, now))
        self.assertTrue(baton.should_check_update(None, 60, now))
        before = now - datetime.timedelta(minutes=59)
        self.assertFalse(baton.should_check_update(before, 60, now))
        before = now - datetime.timedelta(minutes=60)
        self.assertTrue(baton.should_check_update(before, 60, now))

    def test_needs_update(self):
        # 内容が同じでバージョンも同じなら更新不要
        self.assertFalse(baton.needs_update("0.10.4", "0.10.4", False))
        # 内容が違えばバージョンが同じでも更新する
        self.assertTrue(baton.needs_update("0.10.4", "0.10.4", True))
        # バージョンが違えば更新する（再インストールは冪等で再起動に収束する）
        self.assertTrue(baton.needs_update("0.10.5", "0.10.4", False))
        self.assertTrue(baton.needs_update("0.10.3", "0.10.4", False))

    def test_update_message(self):
        msg = baton.update_message(False, "0.10.9", "0.10.9", True)
        self.assertIn("最新です", msg)
        self.assertIn("v0.10.9", msg)
        self.assertIn("ファイル一致", msg)
        msg = baton.update_message(True, "0.10.9", "0.10.10", True)
        self.assertIn("更新しました", msg)
        self.assertIn("v0.10.9", msg)
        self.assertIn("v0.10.10", msg)

    def test_update_summary(self):
        self.assertEqual(
            baton.update_summary(False, "1.2.3", "1.2.3"),
            "✓ 最新です（v1.2.3）",
        )
        self.assertEqual(
            baton.update_summary(True, "1.2.3", "1.2.4"),
            "更新しました（v1.2.3 → v1.2.4）",
        )
        self.assertIn("?", baton.update_summary(True, "1.2.3", None))

    def test_update_check_busy(self):
        self.assertTrue(baton.UPDATE_LOCK.acquire(blocking=False))
        try:
            result = baton.run_update_check(reason="test")
            self.assertFalse(result["updated"])
            self.assertIn("確認中", result["result"])
            self.assertEqual(result["summary"], "確認中…")
        finally:
            baton.UPDATE_LOCK.release()

    def test_read_version(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "baton"
            path.write_text('VERSION = "0.7.0"\n', encoding="utf-8")
            self.assertEqual(baton.read_version(path), "0.7.0")
            self.assertIsNone(baton.read_version(Path(directory) / "missing"))

    def test_run_update_check_no_repo(self):
        original = dict(baton.UPDATE_STATE)
        try:
            baton.UPDATE_STATE["repo"] = "/tmp/definitely-not-a-baton-repo-xyz"
            result = baton.run_update_check(reason="test")
            self.assertFalse(result["updated"])
            self.assertIn("skip", result["result"])
            self.assertIsNotNone(baton.UPDATE_STATE["lastCheck"])
        finally:
            baton.UPDATE_STATE.update(original)

    def test_git_pull_ff_only_local(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main", str(repo)], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"],
                           check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"],
                           check=True, capture_output=True)
            (repo / "f").write_text("x", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(repo)],
                           check=True, capture_output=True)
            ok, detail = baton.git_pull_ff_only(repo)
            self.assertTrue(ok, detail)

    def test_git_upstream_follows_branch(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main", str(repo)], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"],
                           check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"],
                           check=True, capture_output=True)
            (repo / "f").write_text("x", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "github", str(repo)],
                           check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "fetch", "github"], check=True,
                           capture_output=True)
            subprocess.run(["git", "-C", str(repo), "branch", "--set-upstream-to=github/main"],
                           check=True, capture_output=True)
            self.assertEqual(baton.git_upstream(repo), "github/main")
            ok, detail = baton.git_pull_ff_only(repo)
            self.assertTrue(ok, detail)

    def test_sync_pymysql(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            (repo / "pymysql").mkdir(parents=True)
            (repo / "pymysql" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
            bin_dir = Path(directory) / "bin"
            bin_dir.mkdir()
            dst = bin_dir / "baton"
            dst.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            # 自動更新は baton だけを差し替えるので、同梱の pymysql も揃える。
            self.assertTrue(baton.sync_pymysql(repo, dst))
            self.assertEqual((bin_dir / "pymysql" / "__init__.py").read_text(
                encoding="utf-8"), "X = 1\n")
            # 同じ内容なら毎回のコピーを避ける。
            self.assertFalse(baton.sync_pymysql(repo, dst))
            (repo / "pymysql" / "__init__.py").write_text("X = 2\n", encoding="utf-8")
            self.assertTrue(baton.sync_pymysql(repo, dst))
            # リポジトリ自身が実行場所のときは触らない。
            self.assertFalse(baton.sync_pymysql(repo, repo / "baton"))

    def test_newer_version(self):
        self.assertTrue(baton.newer_version("0.10.238", "0.10.237"))
        self.assertFalse(baton.newer_version("0.10.9", "0.10.10"))
        self.assertFalse(baton.newer_version("0.10.237", "0.10.237"))
        self.assertFalse(baton.newer_version("0.10.236", "0.10.237"))
        self.assertFalse(baton.newer_version("", "0.10.237"))
        self.assertFalse(baton.newer_version("x.y.z", "0.10.237"))

    def test_repo_is_newer_and_deploys_without_pull(self):
        original = dict(baton.UPDATE_STATE)
        original_installed = baton.installed_path
        original_pull = baton.git_pull_ff_only
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            repo.mkdir()
            (repo / ".git").mkdir()
            src = repo / "baton"
            src.write_text('VERSION = "999.0.0"\nprint("new")\n', encoding="utf-8")
            dst = Path(directory) / "installed-baton"
            dst.write_text('VERSION = "0.0.1"\n', encoding="utf-8")
            try:
                baton.installed_path = lambda: dst
                baton.UPDATE_STATE["repo"] = str(repo)
                self.assertTrue(baton.repo_is_newer(repo))
                # git pull が失敗しても、リポジトリの版が新しければ配置する。
                baton.git_pull_ff_only = lambda _repo: (False, "offline")
                result = baton.run_update_check(reason="test")
                self.assertTrue(result["updated"])
                self.assertEqual(dst.read_text(encoding="utf-8"), src.read_text(encoding="utf-8"))
            finally:
                baton.installed_path = original_installed
                baton.git_pull_ff_only = original_pull
                baton.UPDATE_STATE.clear()
                baton.UPDATE_STATE.update(original)


if __name__ == "__main__":
    unittest.main()
