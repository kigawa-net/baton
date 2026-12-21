"""pod に作業ディレクトリが無い 404 を、clone して1回だけ再送する。"""
import importlib.machinery
import importlib.util
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
loader = importlib.machinery.SourceFileLoader("baton_autoclone", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_autoclone", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

D = "/home/kigawa/dev/kigawa-net/kivra"


def missing():
    return baton.RelayError(f"OpenCode POST /x が 404 を返しました: Location not found: {D}", 404)


class AutoCloneTest(unittest.TestCase):
    def setUp(self):
        baton._CLONE_TRIED.clear()

    def test_missing_location_parses(self):
        self.assertEqual(baton.missing_location(missing()), D)
        self.assertIsNone(baton.missing_location(baton.RelayError("Session not found: x", 404)))
        self.assertIsNone(baton.missing_location(baton.RelayError(f"Location not found: {D}", 500)))

    def test_clone_then_retry_once(self):
        calls = [missing(), {"ok": True}]
        def inner(*a, **k):
            r = calls.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.object(baton, "_coldstart_request", side_effect=inner), \
             mock.patch.object(baton, "coldstart_is_target", return_value=True), \
             mock.patch.object(baton, "ensure_pod_directory", return_value=True) as ens:
            out = baton.coldstart_request("kivra", None, "POST", "/x", {})
        self.assertEqual(out, {"ok": True})
        ens.assert_called_once_with("kivra", D)

    def test_no_retry_when_clone_fails_or_get(self):
        with mock.patch.object(baton, "_coldstart_request", side_effect=missing()), \
             mock.patch.object(baton, "coldstart_is_target", return_value=True), \
             mock.patch.object(baton, "ensure_pod_directory", return_value=False):
            with self.assertRaises(baton.RelayError):
                baton.coldstart_request("kivra", None, "POST", "/x", {})
        with mock.patch.object(baton, "_coldstart_request", side_effect=missing()), \
             mock.patch.object(baton, "coldstart_is_target", return_value=True), \
             mock.patch.object(baton, "ensure_pod_directory") as ens:
            with self.assertRaises(baton.RelayError):
                baton.coldstart_request("kivra", None, "GET", "/x")
        ens.assert_not_called()

    def test_source_rejects_outside_root_and_credentials(self):
        self.assertIsNone(baton.clone_source_for("/etc"))
        self.assertIsNone(baton.clone_source_for("/home/kigawa/dev/../x"))
        self.assertIsNone(baton.clone_source_for("/home/kigawa/dev/nonexistent/zzz"))

    def test_ensure_runs_kubectl_with_args_and_throttles(self):
        with mock.patch.object(baton, "clone_plan_for", return_value=("github", "https://github.com/o/r.git", "")), \
             mock.patch.object(baton, "kubectl_run") as run:
            self.assertTrue(baton.ensure_pod_directory("kivra", D))
            self.assertFalse(baton.ensure_pod_directory("kivra", D))  # 連打しない
        args = run.call_args[0][0]
        self.assertEqual(args[:3], ["exec", "deploy/" + baton.pod_full_of("kivra"), "--"])
        self.assertIn("https://github.com/o/r.git", args)
        self.assertIn(D, args)

    def test_failed_kubectl_returns_false(self):
        with mock.patch.object(baton, "clone_plan_for", return_value=("github", "https://github.com/o/r.git", "")), \
             mock.patch.object(baton, "kubectl_run", side_effect=baton.RelayError("x", 502)):
            self.assertFalse(baton.ensure_pod_directory("kivra", D))

    def _with_table(self, table):
        return (mock.patch.object(baton, "db_enabled", return_value=True),
                mock.patch.object(baton, "clone_table", return_value=table))

    def test_table_exact_and_worktree_fallback(self):
        table = {"/home/kigawa/dev/one/RpgCore": {"remote": "origin",
                 "url": "https://github.com/OneServerMC/RpgCore.git", "branch": "main"},
                 "/home/kigawa/dev/x/y": {"remote": "origin", "url": "https://u:p@github.com/o/y.git"}}
        a, b = self._with_table(table)
        # ホストのチェックアウトは無い前提（k8s 版）。.git の有無だけを差し替える
        with a, b, mock.patch.object(baton.os.path, "exists", return_value=False):
            # 完全一致は branch もそのまま
            self.assertEqual(baton.clone_plan_for("/home/kigawa/dev/one/RpgCore"),
                             ("origin", "https://github.com/OneServerMC/RpgCore.git", "main"))
            # worktree は本体の remote で既定ブランチ（branch は空）
            self.assertEqual(baton.clone_plan_for("/home/kigawa/dev/one/RpgCore-wt-cooking"),
                             ("origin", "https://github.com/OneServerMC/RpgCore.git", ""))
            # 認証情報つきの URL は使わない
            self.assertIsNone(baton.clone_plan_for("/home/kigawa/dev/x/y"))
            # 表に無いものは None
            self.assertIsNone(baton.clone_plan_for("/home/kigawa/dev/none/zzz"))
            self.assertIsNone(baton.clone_plan_for("/etc"))

    def test_source_for_is_first_two_of_plan(self):
        with mock.patch.object(baton, "clone_plan_for", return_value=("a", "https://h/r.git", "b")):
            self.assertEqual(baton.clone_source_for(D), ("a", "https://h/r.git"))


if __name__ == "__main__":
    unittest.main()
