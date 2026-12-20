import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("mcp_secrets", str(ROOT / "mcp-secrets"))
spec = importlib.util.spec_from_loader("mcp_secrets", loader)
mcp = importlib.util.module_from_spec(spec)
loader.exec_module(mcp)


def pod_env(tmp, short="docs"):
    """pod 内相当の環境。XDG_STATE_HOME=/data/opencode/state/pods/<short> を模す。"""
    xdg = str(Path(tmp) / "pods" / short)
    return {"HOME": tmp, "XDG_STATE_HOME": xdg, "BATON_POD_PASSWORD_BASE": ""}


class LocationsTest(unittest.TestCase):
    def test_pod_auto_detect(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                base, short = mcp._locations(None)
                self.assertEqual(short, "docs")
                self.assertEqual(base, Path(td) / "pods")
                d, s = mcp._secret_dir(None)
                self.assertEqual(d, Path(td) / "pods" / "docs" / "secrets")
                self.assertEqual(s, "docs")

    def test_explicit_backend_and_base(self):
        with tempfile.TemporaryDirectory() as td:
            env = pod_env(td, "docs")
            env["BATON_POD_PASSWORD_BASE"] = str(Path(td) / "custom")
            with mock.patch.dict(os.environ, env, clear=False):
                base, short = mcp._locations("other")
                self.assertEqual(short, "other")
                self.assertEqual(base, Path(td) / "custom")

    def test_fallback_without_xdg(self):
        with tempfile.TemporaryDirectory() as td:
            env = {"HOME": td, "BATON_POD_PASSWORD_BASE": ""}
            with mock.patch.dict(os.environ, env, clear=False):
                if "XDG_STATE_HOME" in os.environ:
                    del os.environ["XDG_STATE_HOME"]
                base, short = mcp._locations(None)
                self.assertEqual(short, "main")
                self.assertEqual(base, Path(td) / ".local" / "state" / "opencode" / "pods")

    def test_bad_backend_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                out = mcp.do_list({"backend": "../x"})
                self.assertTrue(out["isError"])


class CrudTest(unittest.TestCase):
    def test_put_get_list_delete(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                out = mcp.do_put({"name": "TOKEN", "value": "abc"})
                self.assertFalse(out["isError"])
                self.assertIn("作成", out["content"][0]["text"])
                path = Path(td) / "pods" / "docs" / "secrets" / "TOKEN"
                self.assertTrue(path.is_file())
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                # 上書きは冪等
                out = mcp.do_put({"name": "TOKEN", "value": "def"})
                self.assertFalse(out["isError"])
                self.assertIn("更新", out["content"][0]["text"])
                # 一覧に値は出ない
                out = mcp.do_list({})
                self.assertFalse(out["isError"])
                self.assertIn("TOKEN", out["content"][0]["text"])
                self.assertNotIn("def", out["content"][0]["text"])
                # 取得
                out = mcp.do_get({"name": "TOKEN"})
                self.assertFalse(out["isError"])
                self.assertTrue(out["content"][0]["text"].endswith("\ndef"))
                # 削除
                out = mcp.do_delete({"name": "TOKEN"})
                self.assertFalse(out["isError"])
                self.assertFalse(path.exists())
                out = mcp.do_get({"name": "TOKEN"})
                self.assertTrue(out["isError"])
                out = mcp.do_delete({"name": "TOKEN"})
                self.assertTrue(out["isError"])

    def test_backend_scoping(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                mcp.do_put({"name": "K", "value": "d1"})
                mcp.do_put({"name": "K", "value": "m1", "backend": "main"})
                self.assertTrue(mcp.do_get({"name": "K"})["content"][0]["text"].endswith("\nd1"))
                self.assertTrue(mcp.do_get({"name": "K", "backend": "main"})["content"][0]["text"].endswith("\nm1"))

    def test_validation(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                for bad in ["", "../x", "a/b", "a b", ".", "..", "x" * 129]:
                    self.assertTrue(mcp.do_put({"name": bad, "value": "v"})["isError"], bad)
                    self.assertTrue(mcp.do_get({"name": bad})["isError"], bad)
                    self.assertTrue(mcp.do_delete({"name": bad})["isError"], bad)
                self.assertTrue(mcp.do_put({"name": "A"})["isError"])
                self.assertTrue(mcp.do_put({"name": "A", "value": ""})["isError"])
                self.assertTrue(mcp.do_put({"name": "A", "value": "x" * (64 * 1024 + 1)})["isError"])


class RequestTest(unittest.TestCase):
    def test_request_stored_for_gui(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                out = mcp.do_request({"name": "GITHUB_TOKEN", "reason": "gh 用"})
                self.assertFalse(out["isError"])
                path = Path(td) / "pods" / "docs" / "secret-requests.json"
                self.assertTrue(path.is_file())
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data[0]["name"], "GITHUB_TOKEN")
                self.assertEqual(data[0]["reason"], "gh 用")
                self.assertNotIn("value", data[0])
                listing = mcp.do_list_requests({})
                self.assertIn("GITHUB_TOKEN", listing["content"][0]["text"])

    def test_request_records_project_dir(self):
        # GUI が該当プロジェクトの会話にだけ出すため、cwd を依頼に残す。
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                with mock.patch.object(mcp.os, "getcwd", return_value="/home/kigawa/dev/x/"):
                    mcp.do_request({"name": "A"})
                path = Path(td) / "pods" / "docs" / "secret-requests.json"
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data[0]["directory"], "/home/kigawa/dev/x")
                # cwd が不明な / のときは保存しない
                with mock.patch.object(mcp.os, "getcwd", return_value="/"):
                    mcp.do_request({"name": "B"})
                data = json.loads(path.read_text(encoding="utf-8"))
                by_name = {item["name"]: item for item in data}
                self.assertNotIn("directory", by_name["B"])

    def test_request_records_session_id(self):
        # GUI の会話カードを依頼元の会話に限るため、セッションIDを依頼に残す。
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                mcp.do_request({"name": "A"}, "ses_abc123")
                path = Path(td) / "pods" / "docs" / "secret-requests.json"
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data[0]["sessionID"], "ses_abc123")
                # 不正なセッションIDは保存しない
                mcp.do_request({"name": "B"}, "a b")
                data = json.loads(path.read_text(encoding="utf-8"))
                by_name = {item["name"]: item for item in data}
                self.assertNotIn("sessionID", by_name["B"])
                # tools/call の _meta から渡った分も保存する
                mcp.handle_request({
                    "jsonrpc": "2.0", "id": 9, "method": "tools/call",
                    "params": {"name": "request_secret", "arguments": {"name": "C"},
                               "_meta": {"ai.opencode/sessionID": "ses_meta1"}}})
                data = json.loads(path.read_text(encoding="utf-8"))
                by_name = {item["name"]: item for item in data}
                self.assertEqual(by_name["C"]["sessionID"], "ses_meta1")

    def test_request_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                mcp.do_request({"name": "A", "reason": "1"})
                mcp.do_request({"name": "A", "reason": "2"})
                path = Path(td) / "pods" / "docs" / "secret-requests.json"
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(len(data), 1)
                self.assertEqual(data[0]["reason"], "2")

    def test_put_clears_request(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                mcp.do_request({"name": "A"})
                mcp.do_put({"name": "A", "value": "v"})
                self.assertIn("ありません", mcp.do_list_requests({})["content"][0]["text"])

    def test_validation(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                for bad in ["", "../x", "a/b", "a b", ".", "..", "x" * 129]:
                    self.assertTrue(mcp.do_request({"name": bad})["isError"], bad)
                self.assertTrue(mcp.do_request({"name": "A", "reason": 1})["isError"])

    def test_get_missing_hints_request(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                out = mcp.do_get({"name": "NOPE"})
                self.assertTrue(out["isError"])
                self.assertIn("request_secret", out["content"][0]["text"])

    def test_list_marks_pending_and_get_says_pending(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                mcp.do_request({"name": "PENDING", "reason": "後で"})
                listed = mcp.do_list({})["content"][0]["text"]
                self.assertIn("PENDING (承認待ち: 後で)", listed)
                got = mcp.do_get({"name": "PENDING"})
                self.assertTrue(got["isError"])
                self.assertIn("承認待ち", got["content"][0]["text"])

    def test_request_existing_secret_is_noop(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                mcp.do_put({"name": "HAVE", "value": "v"})
                out = mcp.do_request({"name": "HAVE"})
                self.assertFalse(out["isError"])
                self.assertIn("既に登録", out["content"][0]["text"])
                self.assertIn("ありません", mcp.do_list_requests({})["content"][0]["text"])


class FromFileTest(unittest.TestCase):
    def test_put_from_file(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                src = Path(td) / "token.txt"
                src.write_text("abc\n", encoding="utf-8")
                out = mcp.do_put_from_file({"name": "TOKEN", "path": str(src)})
                self.assertFalse(out["isError"])
                text = out["content"][0]["text"]
                self.assertIn("登録しました", text)
                self.assertIn("sha256", text)
                self.assertNotIn("abc", text)  # 値は応答に出さない
                path = Path(td) / "pods" / "docs" / "secrets" / "TOKEN"
                self.assertEqual(path.read_text(encoding="utf-8"), "abc\n")
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertTrue(src.is_file())  # 既定では元ファイルを残す

    def test_remove_source(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                src = Path(td) / "token.txt"
                src.write_text("v", encoding="utf-8")
                out = mcp.do_put_from_file(
                    {"name": "TOKEN", "path": str(src), "removeSource": True})
                self.assertFalse(out["isError"])
                self.assertFalse(src.exists())

    def test_updates_and_clears_request(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                mcp.do_request({"name": "TOKEN"})
                src = Path(td) / "a.txt"
                src.write_text("v1", encoding="utf-8")
                self.assertFalse(mcp.do_put_from_file({"name": "TOKEN", "path": str(src)})["isError"])
                src.write_text("v2", encoding="utf-8")
                out = mcp.do_put_from_file({"name": "TOKEN", "path": str(src)})
                self.assertIn("更新しました", out["content"][0]["text"])
                got = mcp.do_get({"name": "TOKEN"})["content"][0]["text"]
                self.assertTrue(got.endswith("\nv2"))
                self.assertIn("ありません", mcp.do_list_requests({})["content"][0]["text"])

    def test_errors(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td), clear=False):
                src = Path(td) / "x.txt"
                self.assertTrue(mcp.do_put_from_file({"name": "A", "path": str(src)})["isError"])
                src.write_text("", encoding="utf-8")
                self.assertTrue(mcp.do_put_from_file({"name": "A", "path": str(src)})["isError"])
                src.write_bytes(b"\xff\xfe")
                self.assertTrue(mcp.do_put_from_file({"name": "A", "path": str(src)})["isError"])
                src.write_text("x" * (64 * 1024 + 1), encoding="utf-8")
                self.assertTrue(mcp.do_put_from_file({"name": "A", "path": str(src)})["isError"])
                self.assertTrue(mcp.do_put_from_file({"name": "A"})["isError"])
                self.assertTrue(mcp.do_put_from_file({"name": "../x", "path": str(src)})["isError"])
                self.assertTrue(mcp.do_put_from_file({"name": "A", "path": td})["isError"])


class ProtocolTest(unittest.TestCase):
    def test_initialize_and_list(self):
        init = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "secrets")
        lst = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = [t["name"] for t in lst["result"]["tools"]]
        self.assertEqual(names, ["list_secrets", "get_secret", "put_secret",
                                 "put_secret_from_file", "request_secret",
                                 "list_secret_requests", "delete_secret"])
        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        unknown = mcp.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                      "params": {"name": "nope", "arguments": {}}})
        self.assertIn("error", unknown)

    def test_call_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, pod_env(td, "docs"), clear=False):
                put = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                          "params": {"name": "put_secret",
                                                   "arguments": {"name": "K", "value": "v"}}})
                self.assertFalse(put["result"]["isError"])
                get = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                          "params": {"name": "get_secret", "arguments": {"name": "K"}}})
                self.assertTrue(get["result"]["content"][0]["text"].endswith("\nv"))


class RegistrationTest(unittest.TestCase):
    def test_project_config_registers_secrets(self):
        # このリポジトリを開くだけで、エージェントから secrets ツールを使える。
        cfg = json.loads((ROOT / "opencode.json").read_text(encoding="utf-8"))
        server = cfg["mcp"]["servers"]["secrets"]
        self.assertEqual(server["type"], "local")
        self.assertEqual(server["command"][0], "python3")
        self.assertTrue(server["command"][1].endswith("mcp-secrets"))

    def test_gui_mentions_mcp_tools(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        start = source.index('data-pane="secrets"')
        pane = source[start:start + 900]
        for name in ("list_secrets", "get_secret", "put_secret", "delete_secret"):
            self.assertIn(name, pane)


if __name__ == "__main__":
    unittest.main()
