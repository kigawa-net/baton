"""git の識別情報 API（/git・/git/project）を実際の HTTP サーバーで検証する。

ハンドラ直呼びのテスト（test_gitconfig）を補い、ルーティング・ステータスコード・
レスポンス構造（UI が期待する形）を含めて確認する。kubectl やホストの git には
触れない（apply 系はすべてモック）。
"""
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_git_http", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_git_http", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class GitHttpEnv:
    """設定と pod 関連の出入りをテスト用の一時領域に閉じ込める。"""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="baton-git-http-")
        base = Path(self.tmp.name)
        self.config_file = base / "baton.json"
        self.projects_file = base / "git-projects.json"
        self.applied = []       # apply_git_everywhere の (name, email)
        self.project_applied = []  # apply_git_project_entry の (entry, items)
        self.synced = []        # sync_pod_git_files の items

    def start(self):
        self._stack = mock.patch.multiple(
            baton,
            CONFIG_FILE=self.config_file,
            GIT_PROJECTS_FILE=self.projects_file,
            host_git_value=lambda key: "kigawa" if key == "name" else "mail@kigawa.net",
            apply_git_everywhere=lambda name, email:
            self.applied.append((name, email)) or [],
            apply_git_project_entry=lambda entry, items:
            self.project_applied.append((dict(entry), json.loads(json.dumps(items)))) or [],
            sync_pod_git_files=lambda items=None: self.synced.append(items),
        )
        self._stack.start()
        return self

    def stop(self):
        self._stack.stop()
        self.tmp.cleanup()


def make_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
    server.directory = tempfile.mkdtemp(prefix="baton-git-http-dir-")
    server.token = ""
    server.require_email = ""
    server.oidc = None
    server.cors = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % server.server_address[1]

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    return base, stop


def request(base, path, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base + path, data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": raw}


class GitHttpTest(unittest.TestCase):
    def setUp(self):
        self.env = GitHttpEnv().start()
        self.base, self.stop = make_server()

    def tearDown(self):
        self.stop()
        self.env.stop()

    def test_get_git_shape(self):
        code, data = request(self.base, "/git")
        self.assertEqual(code, 200)
        self.assertEqual(data["global"], {"name": "", "email": ""})
        self.assertEqual(data["host"], {"name": "kigawa",
                                        "email": "mail@kigawa.net"})
        self.assertEqual(data["projects"], [])

    def test_ui_has_git_fields(self):
        req = urllib.request.Request(self.base + "/")
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8")
        self.assertIn('id="cfg-git-name"', html)
        self.assertIn('id="cfg-git-email"', html)

    def test_patch_git_saves_and_applies(self):
        code, data = request(self.base, "/git", method="PATCH",
                             body={"name": "Kigawa Taro", "email": "k@example.com"})
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        saved = json.loads(self.env.config_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["git_name"], "Kigawa Taro")
        self.assertEqual(saved["git_email"], "k@example.com")
        self.assertEqual(self.env.applied, [("Kigawa Taro", "k@example.com")])
        # GET も保存後の値を返す
        code, data = request(self.base, "/git")
        self.assertEqual(data["global"], {"name": "Kigawa Taro",
                                          "email": "k@example.com"})

    def test_patch_git_clears_with_empty(self):
        self.env.config_file.write_text(json.dumps(
            {"git_name": "T", "git_email": "t@t"}), encoding="utf-8")
        code, data = request(self.base, "/git", method="PATCH", body={"name": ""})
        self.assertEqual(code, 200)
        self.assertEqual(self.env.applied, [("", "t@t")])
        saved = json.loads(self.env.config_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["git_name"], "")

    def test_patch_git_rejects_bad_email(self):
        code, data = request(self.base, "/git", method="PATCH",
                             body={"email": "not-an-email"})
        self.assertEqual(code, 400)
        self.assertIn("メールアドレス", data["error"])

    def test_project_upsert_get_delete_flow(self):
        body = {"directory": "/home/kigawa/dev/proj", "name": "N",
                "email": "n@example.com"}
        code, data = request(self.base, "/git/project", method="POST", body=body)
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["projects"], [{**body}])
        self.assertEqual(self.env.project_applied[-1][0]["directory"],
                         "/home/kigawa/dev/proj")
        self.assertTrue(self.env.synced)
        # 一覧に載る
        code, data = request(self.base, "/git")
        self.assertEqual(data["projects"], [{**body}])
        # 更新（上書き）
        code, data = request(self.base, "/git/project", method="POST",
                             body={"directory": "/home/kigawa/dev/proj",
                                   "email": "new@example.com"})
        self.assertEqual(code, 200)
        self.assertEqual(data["projects"], [
            {"directory": "/home/kigawa/dev/proj", "name": "",
             "email": "new@example.com"}])
        # 削除
        code, data = request(
            self.base,
            "/git/project?directory=" + urllib.parse.quote("/home/kigawa/dev/proj",
                                                          safe=""),
            method="DELETE")
        self.assertEqual(code, 200)
        self.assertEqual(data["projects"], [])
        # もう一度削除すると 404
        code, data = request(
            self.base,
            "/git/project?directory=" + urllib.parse.quote("/home/kigawa/dev/proj",
                                                          safe=""),
            method="DELETE")
        self.assertEqual(code, 404)

    def test_project_rejects_relative_directory(self):
        code, data = request(self.base, "/git/project", method="POST",
                             body={"directory": "relative", "name": "N"})
        self.assertEqual(code, 400)
        self.assertIn("directory", data["error"])

    def test_config_patch_applies_git_keys(self):
        # 基本設定の保存（PATCH /config）でも git を反映する（UI の保存ボタンの経路）。
        code, data = request(self.base, "/config", method="PATCH",
                             body={"git_email": "cfg@example.com"})
        self.assertEqual(code, 200)
        self.assertEqual(data["config"].get("git_email"), "cfg@example.com")
        self.assertEqual(self.env.applied, [("", "cfg@example.com")])


if __name__ == "__main__":
    unittest.main()
