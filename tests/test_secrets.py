"""シークレットの記録: podごとのファイル保存 + GUI入力。"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_secrets", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_secrets", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- secret pod path (shared, testable) ---"
END = "// --- /secret pod path ---"


class SecretsBackendTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.d.name) / "pods"
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.p_base = mock.patch.object(baton, "POD_PASSWORD_BASE", self.base)
        self.p_file = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.p_base.start()
        self.p_file.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        self.p_base.stop()
        self.p_file.stop()
        self.d.cleanup()

    def test_main_only_without_backends_file(self):
        # backends.json が無ければ main のみ
        res = baton.list_secrets(None)
        self.assertEqual(res["backend"], "main")
        self.assertEqual(res["backends"], ["main"])
        self.assertEqual(res["secrets"], [])
        self.assertTrue(res["podDir"].endswith("/pods/main/secrets"))

    def test_unknown_backend_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.list_secrets("nope")

    def test_create_get_update_delete(self):
        out = baton.create_secret({"backend": "main", "name": "GITHUB_TOKEN", "value": "abc"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["podPath"], "/data/opencode/state/pods/main/secrets/GITHUB_TOKEN")
        path = self.base / "main" / "secrets" / "GITHUB_TOKEN"
        self.assertTrue(path.is_file())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        # 重複は拒否
        with self.assertRaises(baton.RelayError):
            baton.create_secret({"backend": "main", "name": "GITHUB_TOKEN", "value": "x"})
        # 一覧は値を含まない
        listed = baton.list_secrets("main")
        self.assertEqual([s["name"] for s in listed["secrets"]], ["GITHUB_TOKEN"])
        self.assertNotIn("value", listed["secrets"][0])
        # 取得
        got = baton.get_secret("main", "GITHUB_TOKEN")
        self.assertEqual(got["value"], "abc")
        # 上書き
        baton.update_secret("GITHUB_TOKEN", {"backend": "main", "value": "def"})
        self.assertEqual(baton.get_secret("main", "GITHUB_TOKEN")["value"], "def")
        # リネーム
        baton.update_secret("GITHUB_TOKEN", {"backend": "main", "newName": "GH_TOKEN"})
        names = [s["name"] for s in baton.list_secrets("main")["secrets"]]
        self.assertEqual(names, ["GH_TOKEN"])
        with self.assertRaises(baton.RelayError):
            baton.get_secret("main", "GITHUB_TOKEN")
        # 変更内容なしは拒否
        with self.assertRaises(baton.RelayError):
            baton.update_secret("GH_TOKEN", {"backend": "main"})
        # 削除
        baton.delete_secret("GH_TOKEN", "main")
        self.assertEqual(baton.list_secrets("main")["secrets"], [])
        with self.assertRaises(baton.RelayError):
            baton.delete_secret("GH_TOKEN", "main")

    def test_backend_scoping(self):
        self.f.write_text(json.dumps({"default": "main", "backends": [
            {"name": "main"}, {"name": "docs", "url": "http://docs:1"}]}), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.create_secret({"backend": "main", "name": "TOKEN", "value": "m"})
        baton.create_secret({"backend": "docs", "name": "TOKEN", "value": "d"})
        self.assertEqual(baton.get_secret("main", "TOKEN")["value"], "m")
        self.assertEqual(baton.get_secret("docs", "TOKEN")["value"], "d")
        # 既定は default の backend
        self.assertEqual(baton.list_secrets(None)["backend"], "main")

    def test_bad_names_rejected(self):
        for bad in ["", "../x", "a/b", "a b", "x" * 129, ".", ".."]:
            with self.assertRaises(baton.RelayError, msg=bad):
                baton.create_secret({"backend": "main", "name": bad, "value": "v"})
            with self.assertRaises(baton.RelayError, msg=bad):
                baton.get_secret("main", bad)
            with self.assertRaises(baton.RelayError, msg=bad):
                baton.delete_secret(bad, "main")

    def test_bad_values_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.create_secret({"backend": "main", "name": "A", "value": ""})
        with self.assertRaises(baton.RelayError):
            baton.create_secret({"backend": "main", "name": "A", "value": "x" * (64 * 1024 + 1)})
        with self.assertRaises(baton.RelayError):
            baton.create_secret({"backend": "main", "name": "A"})
        with self.assertRaises(baton.RelayError):
            baton.create_secret("not-a-dict")

    def test_rename_conflict(self):
        baton.create_secret({"backend": "main", "name": "A", "value": "1"})
        baton.create_secret({"backend": "main", "name": "B", "value": "2"})
        with self.assertRaises(baton.RelayError):
            baton.update_secret("A", {"backend": "main", "newName": "B"})
        # 失敗しても元は残る
        self.assertEqual(baton.get_secret("main", "A")["value"], "1")


class SecretRequestTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.d.name) / "pods"
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.p_base = mock.patch.object(baton, "POD_PASSWORD_BASE", self.base)
        self.p_file = mock.patch.object(baton, "BACKENDS_FILE", self.f)
        self.p_base.start()
        self.p_file.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        self.p_base.stop()
        self.p_file.stop()
        self.d.cleanup()

    def test_request_list_and_approve(self):
        out = baton.create_secret_request(
            {"backend": "main", "name": "GITHUB_TOKEN", "reason": "gh 用"})
        self.assertTrue(out["ok"])
        self.assertFalse(out["updated"])
        path = self.base / "main" / "secret-requests.json"
        self.assertTrue(path.is_file())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        listed = baton.list_secret_requests("main")
        self.assertEqual([r["name"] for r in listed["requests"]], ["GITHUB_TOKEN"])
        self.assertEqual(listed["requests"][0]["reason"], "gh 用")
        # 承認するとファイルができ、依頼は消える
        out = baton.approve_secret_request("GITHUB_TOKEN", {"backend": "main", "value": "abc"})
        self.assertEqual(out["podPath"], "/data/opencode/state/pods/main/secrets/GITHUB_TOKEN")
        secret = self.base / "main" / "secrets" / "GITHUB_TOKEN"
        self.assertEqual(secret.read_text(encoding="utf-8"), "abc")
        self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o600)
        self.assertEqual(baton.list_secret_requests("main")["requests"], [])

    def test_request_is_idempotent(self):
        baton.create_secret_request({"backend": "main", "name": "A", "reason": "1"})
        out = baton.create_secret_request({"backend": "main", "name": "A", "reason": "2"})
        self.assertTrue(out["updated"])
        reqs = baton.list_secret_requests("main")["requests"]
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["reason"], "2")

    def test_approve_without_request(self):
        with self.assertRaises(baton.RelayError):
            baton.approve_secret_request("NOPE", {"backend": "main", "value": "v"})

    def test_reject(self):
        baton.create_secret_request({"backend": "main", "name": "A"})
        baton.delete_secret_request("A", "main")
        self.assertEqual(baton.list_secret_requests("main")["requests"], [])
        with self.assertRaises(baton.RelayError):
            baton.delete_secret_request("A", "main")

    def test_bad_request_names(self):
        for bad in ("", "../x", "a/b", "a b", ".", "..", "x" * 129):
            with self.assertRaises(baton.RelayError, msg=bad):
                baton.create_secret_request({"backend": "main", "name": bad})

    def test_direct_create_clears_request(self):
        baton.create_secret_request({"backend": "main", "name": "A"})
        baton.create_secret({"backend": "main", "name": "A", "value": "v"})
        self.assertEqual(baton.list_secret_requests("main")["requests"], [])

    def test_existing_secret_not_requested(self):
        baton.create_secret({"backend": "main", "name": "A", "value": "v"})
        out = baton.create_secret_request({"backend": "main", "name": "A"})
        self.assertTrue(out["alreadyExists"])
        self.assertEqual(baton.list_secret_requests("main")["requests"], [])

    def test_request_directory_recorded(self):
        # 依頼元のディレクトリを保存し、会話への表示を絞り込めるようにする。
        out = baton.create_secret_request(
            {"backend": "main", "name": "A", "directory": "/home/kigawa/dev/x/"})
        self.assertEqual(out["request"]["directory"], "/home/kigawa/dev/x")
        self.assertEqual(baton.list_secret_requests("main")["requests"][0]["directory"],
                         "/home/kigawa/dev/x")
        # 更新でディレクトリ指定が無ければ、記録済みの値を残す。
        baton.create_secret_request({"backend": "main", "name": "A", "reason": "r"})
        self.assertEqual(baton.list_secret_requests("main")["requests"][0]["directory"],
                         "/home/kigawa/dev/x")
        # 相対パスは保存しない
        baton.create_secret_request({"backend": "main", "name": "B", "directory": "rel"})
        reqs = {r["name"]: r for r in baton.list_secret_requests("main")["requests"]}
        self.assertEqual(reqs["B"]["directory"], "")

    def test_request_session_recorded(self):
        # 依頼元のセッションIDを保存し、会話への表示をその会話に限れるようにする。
        out = baton.create_secret_request(
            {"backend": "main", "name": "A", "sessionID": "ses_x1"})
        self.assertEqual(out["request"]["sessionID"], "ses_x1")
        self.assertEqual(baton.list_secret_requests("main")["requests"][0]["sessionID"],
                         "ses_x1")
        # 不正な sessionID は保存しない
        baton.create_secret_request({"backend": "main", "name": "B", "sessionID": "a b"})
        reqs = {r["name"]: r for r in baton.list_secret_requests("main")["requests"]}
        self.assertEqual(reqs["B"]["sessionID"], "")
        # 更新で sessionID 指定が無ければ、記録済みの値を残す
        baton.create_secret_request({"backend": "main", "name": "A", "reason": "r"})
        reqs = {r["name"]: r for r in baton.list_secret_requests("main")["requests"]}
        self.assertEqual(reqs["A"]["sessionID"], "ses_x1")

    def test_routes_wired(self):
        self.assertIn('"/secret-requests": lambda', SOURCE)
        self.assertIn("list_secret_requests(", SOURCE)
        self.assertIn("create_secret_request(body or {})", SOURCE)
        self.assertIn('parts[2] == "approve"', SOURCE)
        self.assertIn("approve_secret_request(parts[1], body or {})", SOURCE)
        self.assertIn("delete_secret_request(", SOURCE)

    def test_gui_wired(self):
        self.assertIn('id="cfg-secret-requests"', SOURCE)
        self.assertIn("function renderSecretRequests()", SOURCE)
        self.assertIn('"/secret-requests" + qs', SOURCE)
        self.assertIn('"/approve"', SOURCE)
        self.assertIn("承認して保存", SOURCE)

    def test_badge_wired(self):
        # 承認待ちは設定ボタンとタブに件数で出す（開かなくても気づける）。
        self.assertIn(".sreqbadge", SOURCE)
        self.assertIn("function refreshSecretRequestBadge()", SOURCE)
        self.assertIn("function secretRequestTabText(", SOURCE)
        self.assertIn("refreshSecretRequestBadge();", SOURCE)
        self.assertIn('id="settings"', SOURCE)

    def test_chat_message_wired(self):
        # 依頼は会話の末尾にメッセージとして出し、その場で承認・却下できる。
        self.assertIn("function buildSecretRequestMessage(", SOURCE)
        self.assertIn('"msg sreqmsg"', SOURCE)
        self.assertIn('"__sreq:" + secretRequestKey(r)', SOURCE)
        self.assertIn("secretRequestsAll", SOURCE)
        self.assertIn("afterSecretRequestChange", SOURCE)
        self.assertIn(".msg.sreqmsg {", SOURCE)
        # 上部の固定バナーは廃止（会話の中に出す）。
        self.assertNotIn('id="secret-request-banner"', SOURCE)

    def test_chat_message_scoped_to_session(self):
        # 無関係なセッションには依頼のカードを出さない（接続先とプロジェクトで絞る）。
        self.assertIn("function secretRequestVisible(", SOURCE)
        self.assertIn("visibleSecretRequests(secretRequestsAll, state.current)", SOURCE)
        self.assertIn('"backend": session.get("backend")', SOURCE)
        # 依頼元のセッションIDがあるときは、その会話にだけ出す（v0.10.475）。
        self.assertIn("if (item.sessionID) return item.sessionID === session.id;", SOURCE)


class SecretsRouteTest(unittest.TestCase):
    def test_routes_wired(self):
        self.assertIn('"/secrets": _get_secrets,', SOURCE)
        self.assertIn("list_secrets(", SOURCE)
        self.assertIn("create_secret(body or {})", SOURCE)
        self.assertIn("update_secret(parts[1], self.read_body() or {})", SOURCE)
        self.assertIn("delete_secret(", SOURCE)
        self.assertIn('parts[0] == "secrets"', SOURCE)

    def test_gui_wired(self):
        self.assertIn('"secrets"', SOURCE)  # CONFIG_TABS
        self.assertIn('data-tab="secrets"', SOURCE)
        self.assertIn('data-pane="secrets"', SOURCE)
        self.assertIn('id="cfg-secrets-filter"', SOURCE)
        self.assertIn('id="secrets-reload"', SOURCE)
        self.assertIn('id="cfg-secret-create"', SOURCE)
        self.assertIn("loadSecrets()", SOURCE)
        self.assertIn('if (name === "secrets") pending = loadSecrets();', SOURCE)

    def test_settings_deeplink_supports_secrets(self):
        # ?settings=secrets は CONFIG_TABS 経由で開ける
        self.assertIn('CONFIG_TABS = ["basic", "projects", "backends", "secrets",', SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class SecretsJsTest(unittest.TestCase):
    def test_pod_path(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
check("pod-path", secretPodPath("docs", "GITHUB_TOKEN"), "/data/opencode/state/pods/docs/secrets/GITHUB_TOKEN");
check("pod-path-main", secretPodPath("main", "A"), "/data/opencode/state/pods/main/secrets/A");
check("tab-text", secretRequestTabText(0), "シークレット");
check("tab-text-2", secretRequestTabText(2), "シークレット（2）");
check("sreq-key", secretRequestKey({backend: "docs", name: "A"}), "docs/A");
check("sreq-other-backend", secretRequestVisible(
  {backend: "docs", name: "A"}, {backend: "main", directory: "/w"}), false);
check("sreq-same-backend-no-dir", secretRequestVisible(
  {backend: "docs", name: "A"}, {backend: "docs", directory: "/w"}), true);
check("sreq-dir-match", secretRequestVisible(
  {backend: "docs", directory: "/w/x", name: "A"}, {backend: "docs", directory: "/w/x/"}), true);
check("sreq-dir-other", secretRequestVisible(
  {backend: "docs", directory: "/w/x", name: "A"}, {backend: "docs", directory: "/w/y"}), false);
check("sreq-session-match", secretRequestVisible(
  {backend: "docs", name: "A", sessionID: "ses_1"}, {backend: "docs", id: "ses_1", directory: "/w"}), true);
check("sreq-session-other", secretRequestVisible(
  {backend: "docs", name: "A", sessionID: "ses_1"}, {backend: "docs", id: "ses_2", directory: "/w"}), false);
check("sreq-session-beats-dir", secretRequestVisible(
  {backend: "docs", name: "A", sessionID: "ses_1", directory: "/w/x"}, {backend: "docs", id: "ses_1", directory: "/w/y"}), true);
check("sreq-single-backend", secretRequestVisible(
  {backend: "main", directory: "/w/x", name: "A"}, {directory: "/w/x/"}), true);
check("sreq-no-session", secretRequestVisible({backend: "main", name: "A"}, null), false);
console.log("secrets-js OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("secrets-js OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
