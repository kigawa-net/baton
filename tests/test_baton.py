import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class BatonTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.original = baton.oc_request

    def tearDown(self):
        baton.oc_request = self.original

    def fake(self, responses):
        def call(method, path, body=None, timeout=120.0):
            self.calls.append((method, path, body))
            for prefix, response in responses:
                if path.startswith(prefix):
                    return response
            raise AssertionError(f"unexpected request: {method} {path}")
        baton.oc_request = call

    def handler(self, directory):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=directory)
        return handler

    def test_request_email(self):
        self.assertEqual(baton.request_email({"X-Auth-Request-Email": "A@B"}), "a@b")
        self.assertEqual(
            baton.request_email({"X-Forwarded-Email": " account@kigawa.net "}),
            "account@kigawa.net",
        )
        self.assertEqual(baton.request_email({}), "")

    def test_shortcut_expansion(self):
        text, name = baton.expand_shortcut("/review 認証まわり", "/home/kigawa/dev")
        self.assertEqual(name, "review")
        self.assertIn("認証まわり", text)
        self.assertNotIn("{{args}}", text)

    def test_unknown_shortcut_is_passthrough(self):
        self.assertEqual(baton.expand_shortcut("/nope hello", "/tmp"), ("/nope hello", None))

    def test_attachments(self):
        with tempfile.TemporaryDirectory() as home:
            directory = Path(home) / "dev"  # ~/dev の中は file: URI
            directory.mkdir()
            path = directory / "a.txt"
            path.write_text("hello", encoding="utf-8")
            with mock.patch.object(baton, "HOME", Path(home)):
                files = baton.resolve_attachments(["a.txt"], str(directory))
                self.assertEqual(files[0]["uri"], "file://" + str(path))
                with self.assertRaises(baton.RelayError):
                    baton.resolve_attachments(["missing.txt"], str(directory))

    def test_prompt_payload(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.object(baton, "HOME", Path(home)):
            (Path(home) / "dev").mkdir()
            directory = str(Path(home) / "dev")
            path = Path(directory) / "a.txt"
            path.write_text("hello", encoding="utf-8")
            self.fake([
                ("/api/session/active", {"data": {}}),
                ("/api/session?", {"data": [{
                    "id": "ses_test0001",
                    "title": "test",
                    "time": {"updated": 1},
                    "location": {"directory": directory},
                }]}),
                ("/api/session/ses_test0001/prompt", {"data": {"id": "msg_test0001"}}),
                ("/api/session/ses_test0001/message", {"data": []}),
                ("/api/session/ses_test0001", {"data": {"model": {"providerID": "p1", "id": "m1"}}}),
            ])
            result = self.handler(directory).prompt({
                "text": "/review 追加",
                "files": ["a.txt"],
            })
        self.assertEqual(result["sessionID"], "ses_test0001")
        self.assertEqual(result["expanded"], "review")
        method, req_path, body = self.calls[-1]
        self.assertEqual((method, req_path), ("POST", "/api/session/ses_test0001/prompt"))
        self.assertIn("追加", body["text"])
        self.assertEqual(body["files"][0]["uri"], "file://" + str(path))

    def test_list_messages(self):
        self.fake([("/api/session/ses_test0001/message", {"data": [
            {"id": "m2", "type": "assistant", "content": [{"type": "text", "text": "reply"}]},
            {"id": "m1", "type": "user", "text": "hello", "files": []},
        ]}), ("/api/session/active", {"data": {}})])
        result = self.handler("/tmp").list_messages({"sessionID": ["ses_test0001"], "limit": ["10"]})
        self.assertEqual([m["role"] for m in result["messages"]], ["user", "assistant"])
        self.assertEqual(result["messages"][0]["text"], "hello")
        self.assertEqual(result["messages"][1]["text"], "reply")

    def test_list_messages(self):
        self.fake([("/api/session/ses_test0001/message", {"data": [
            {"id": "m2", "type": "assistant", "content": [{"type": "text", "text": "reply"}]},
            {"id": "m1", "type": "user", "text": "hello", "files": [{"uri": "file:///tmp/a"}]},
        ]}), ("/api/session/active", {"data": {}})])
        result = self.handler("/tmp").list_messages({"sessionID": ["ses_test0001"], "limit": ["10"]})
        self.assertEqual(result["messages"][0]["role"], "user")
        self.assertEqual(result["messages"][0]["text"], "hello")
        self.assertEqual(result["messages"][0]["files"], 1)
        self.assertEqual(result["messages"][1]["text"], "reply")

    def test_session_crud(self):
        with tempfile.TemporaryDirectory() as directory:
            self.fake([
                ("/api/session?", {"data": [{
                    "id": "ses_test0001",
                    "title": "test",
                    "time": {"created": 1, "updated": 2, "viewed": 3},
                    "location": {"directory": directory},
                }]}),
                ("/api/session/active", {"data": {}}),
            ])
            listed = self.handler(directory).list_sessions({"limit": ["5"], "archived": ["all"]})
            self.assertEqual(listed["sessions"][0]["id"], "ses_test0001")
            self.assertEqual(listed["sessions"][0]["viewed"], 3)
            self.assertFalse(listed["sessions"][0]["archived"])

            self.fake([
                ("/api/session", {"data": {
                    "id": "ses_new0001",
                    "title": "new",
                    "time": {"created": 1, "updated": 2},
                    "location": {"directory": directory},
                }}),
            ])
            created = self.handler(directory).create_session_route({
                "title": "new",
                "directory": directory,
            })
            self.assertEqual(created["session"]["id"], "ses_new0001")
            self.assertEqual(self.calls[-1][2]["location"], {"directory": directory})

            self.fake([("/api/session/ses_new0001", None)])
            self.handler(directory).update_session("ses_new0001", {"title": "renamed"})
            self.assertEqual(self.calls[-1][2], {"title": "renamed"})

            self.fake([("/api/session/ses_new0001", None)])
            self.handler(directory).delete_session("ses_new0001")
            self.assertEqual(self.calls[-1][:2], ("DELETE", "/api/session/ses_new0001"))

    def test_archive_updates_cache_flag(self):
        # アーカイブの変更は停止中 pod 用のキャッシュにも反映する（判定の更新）。
        with tempfile.TemporaryDirectory() as directory:
            for archived, expect in ((True, ("ses_new0001", True)),
                                     (False, ("ses_new0001", False))):
                self.fake([("/api/session/ses_new0001", None)])
                with mock.patch.object(baton, "session_cache_note_archived") as note:
                    self.handler(directory).update_session(
                        "ses_new0001", {"archived": archived})
                    note.assert_called_once_with(*expect)
            # タイトル変更はアーカイブ判定に触らない。
            self.fake([("/api/session/ses_new0001", None)])
            with mock.patch.object(baton, "session_cache_note_archived") as note:
                self.handler(directory).update_session("ses_new0001", {"title": "x"})
                note.assert_not_called()

    def test_interrupt(self):
        self.fake([("/api/session/ses_test0001/interrupt", {"data": {"interrupted": True}})])
        result = self.handler("/tmp").interrupt_session("ses_test0001")
        self.assertEqual(self.calls[-1][:2], ("POST", "/api/session/ses_test0001/interrupt"))
        self.assertEqual(result, {"ok": True, "interrupted": True})
        with self.assertRaises(baton.RelayError):
            self.handler("/tmp").interrupt_session("bogus")

    def test_list_projects(self):
        projects = [{
            "id": "prj_1",
            "name": "infra",
            "canonical": "/home/kigawa/dev/kigawa-net/infra",
            "time": {"created": 1, "updated": 2},
        }]
        # fetch_all_projects はバックエンド設定があれば実サーバーへ問い合わせるため、
        # 設定なし（oc_request へフォールバック）にして偽の応答を当てる。
        with mock.patch.object(baton, "load_backends", lambda: None):
            self.fake([("/api/project", projects)])
            result = self.handler("/tmp").list_projects_route()
            self.assertEqual(result["projects"][0]["directory"], "/home/kigawa/dev/kigawa-net/infra")
            self.assertEqual(result["projects"][0]["name"], "infra")
            self.fake([("/api/project", {"data": projects})])
            result = self.handler("/tmp").list_projects_route()
            self.assertEqual(len(result["projects"]), 1)

    def test_list_sessions_project_filter(self):
        self.fake([
            ("/api/session?", {"data": []}),
            ("/api/session/active", {"data": {}}),
        ])
        self.handler("/tmp").list_sessions({"project": ["prj_1"], "limit": ["5"]})
        method, path, _ = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertIn("project=prj_1", path)
        self.assertNotIn("directory=", path)


class NewDirectoryTest(unittest.TestCase):
    """新規作成ダイアログで存在しないディレクトリを指定したとき、作成してセッションを作る。"""

    def setUp(self):
        self.calls = []
        self.original = baton.oc_request
        self.original_home = baton.HOME
        # 作成先の制限（ホーム配下）を一時ディレクトリにする。
        self.tmp_home = tempfile.TemporaryDirectory()
        baton.HOME = Path(self.tmp_home.name)

    def tearDown(self):
        baton.oc_request = self.original
        baton.HOME = self.original_home
        self.tmp_home.cleanup()

    def fake(self, responses):
        def call(method, path, body=None, timeout=120.0):
            self.calls.append((method, path, body))
            for prefix, response in responses:
                if path.startswith(prefix):
                    return response
            raise AssertionError(f"unexpected request: {method} {path}")
        baton.oc_request = call

    def handler(self, directory):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=directory)
        return handler

    def test_missing_directory_without_flag_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=self.tmp_home.name) as root:
            missing = os.path.join(root, "newproj")
            with self.assertRaises(baton.RelayError) as ctx:
                self.handler(root).create_session_route({"directory": missing})
            self.assertIn("存在しません", str(ctx.exception))
            self.assertFalse(os.path.exists(missing))
            self.assertEqual(self.calls, [])

    def test_create_directory_flag_creates_folder(self):
        with tempfile.TemporaryDirectory(dir=self.tmp_home.name) as root:
            missing = os.path.join(root, "newproj")
            self.fake([("/api/session", {"data": {
                "id": "ses_new0001", "title": "new",
                "time": {"created": 1, "updated": 2},
                "location": {"directory": missing},
            }})])
            created = self.handler(root).create_session_route(
                {"directory": missing, "title": "new", "createDirectory": True})
            self.assertTrue(os.path.isdir(missing))
            self.assertEqual(created["session"]["id"], "ses_new0001")
            self.assertEqual(self.calls[-1][2]["location"], {"directory": missing})

    def test_create_directory_is_limited_to_home(self):
        # HOME の外は作れない。
        with tempfile.TemporaryDirectory() as outside:
            with self.assertRaises(baton.RelayError) as ctx:
                baton.create_directory(outside)
            self.assertIn("配下だけ", str(ctx.exception))
            self.assertFalse(os.path.exists(os.path.join(outside, "x")))

    def test_create_directory_rejects_relative_path(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.create_directory("relative/dir")
        self.assertIn("絶対パス", str(ctx.exception))

    def test_create_directory_ignores_existing(self):
        with tempfile.TemporaryDirectory(dir=self.tmp_home.name) as root:
            self.assertEqual(baton.create_directory(root), str(Path(root).resolve()))


class SteerPromptTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.original = baton.oc_request

    def tearDown(self):
        baton.oc_request = self.original

    def fake(self, active_ids, interrupt_ok=True):
        def call(method, path, body=None, timeout=120.0):
            self.calls.append((method, path, body))
            if path.startswith("/api/session/active"):
                return {"data": {sid: True for sid in active_ids}}
            if path == "/api/session/ses_1/interrupt":
                if not interrupt_ok:
                    raise baton.RelayError("busy", 500)
                return {"data": {"interrupted": True}}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            if path == "/api/session/ses_1/prompt":
                return {"data": {"id": "msg_new"}}
            raise AssertionError(f"unexpected request: {method} {path}")
        baton.oc_request = call

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def paths(self):
        return [(m, p) for m, p, _ in self.calls]

    def test_steer_interrupts_busy_session(self):
        self.fake(["ses_1"])
        result = self.handler().prompt({"text": "hi", "sessionID": "ses_1", "delivery": "steer"})
        self.assertTrue(result["steered"])
        self.assertIn(("POST", "/api/session/ses_1/interrupt"), self.paths())
        method, path, body = self.calls[-1]
        self.assertEqual((method, path), ("POST", "/api/session/ses_1/prompt"))
        self.assertNotIn("delivery", body)

    def test_steer_idle_keeps_delivery(self):
        self.fake([])
        result = self.handler().prompt({"text": "hi", "sessionID": "ses_1", "delivery": "steer"})
        self.assertFalse(result["steered"])
        self.assertNotIn(("POST", "/api/session/ses_1/interrupt"), self.paths())
        _, _, body = self.calls[-1]
        self.assertEqual(body.get("delivery"), "steer")

    def test_queue_never_interrupts(self):
        self.fake(["ses_1"])
        result = self.handler().prompt({"text": "hi", "sessionID": "ses_1", "delivery": "queue"})
        self.assertFalse(result["steered"])
        self.assertNotIn(("POST", "/api/session/ses_1/interrupt"), self.paths())
        _, _, body = self.calls[-1]
        self.assertEqual(body.get("delivery"), "queue")

    def test_omitted_delivery_defaults_to_queue(self):
        # API/MCP/外部連携で delivery を省略しても割り込まない（queue）。
        self.fake(["ses_1"])
        result = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertFalse(result["steered"])
        self.assertNotIn(("POST", "/api/session/ses_1/interrupt"), self.paths())
        _, _, body = self.calls[-1]
        self.assertEqual(body.get("delivery"), "queue")

    def test_interrupt_failure_falls_back_to_steer(self):
        self.fake(["ses_1"], interrupt_ok=False)
        result = self.handler().prompt({"text": "hi", "sessionID": "ses_1", "delivery": "steer"})
        self.assertFalse(result["steered"])
        _, _, body = self.calls[-1]
        self.assertEqual(body.get("delivery"), "steer")


if __name__ == "__main__":
    unittest.main()
