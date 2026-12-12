import importlib.machinery
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("mcp_package_install", str(ROOT / "mcp-package-install"))
spec = importlib.util.spec_from_loader("mcp_package_install", loader)
mcp = importlib.util.module_from_spec(spec)
loader.exec_module(mcp)


class InstallTest(unittest.TestCase):
    def test_detect_npm(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "package.json").write_text("{}", encoding="utf-8")
            out = mcp.do_detect({"directory": td})
            self.assertFalse(out["isError"])
            self.assertIn("npm", out["content"][0]["text"])

    def test_detect_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            found = mcp.detect_manager(td)
            self.assertEqual(found["manager"], "unknown")

    def test_reject_bad_package(self):
        with tempfile.TemporaryDirectory() as td:
            out = mcp.do_install({"directory": td, "packages": ["foo;rm -rf /"]})
            self.assertTrue(out["isError"])
            out = mcp.do_install({"directory": td, "packages": ["-g"]})
            self.assertTrue(out["isError"])

    def test_reject_relative_dir(self):
        out = mcp.do_install({"directory": "relative", "packages": ["x"]})
        self.assertTrue(out["isError"])

    def test_reject_unknown_manager(self):
        with tempfile.TemporaryDirectory() as td:
            out = mcp.do_install({"directory": td, "packages": ["x"], "manager": "apt"})
            self.assertTrue(out["isError"])

    def test_build_npm_dev(self):
        with tempfile.TemporaryDirectory() as td:
            cmd = mcp.build_command("npm", ["react"], True, Path(td))
            self.assertEqual(cmd[:4], ["npm", "install", "--no-audit", "--no-fund"])
            self.assertIn("-D", cmd)

    def test_install_success_mock(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "package.json").write_text("{}", encoding="utf-8")
            fake = subprocess.CompletedProcess(args=["npm"], returncode=0, stdout="ok", stderr="")
            with mock.patch.object(mcp.subprocess, "run", return_value=fake) as r:
                out = mcp.do_install({"directory": td, "packages": ["left-pad"], "manager": "npm"})
                self.assertFalse(out["isError"])
                self.assertIn("left-pad", out["content"][0]["text"])
                r.assert_called_once()
                self.assertNotIn("shell", [c for c in r.call_args[0]])

    def test_protocol(self):
        init = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "package-install")
        lst = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = [t["name"] for t in lst["result"]["tools"]]
        self.assertIn("install_packages", names)
        self.assertIn("run_shell", names)
        # 通知には応答しない
        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        unknown = mcp.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                      "params": {"name": "nope", "arguments": {}}})
        self.assertIn("error", unknown)

    def test_shell_echo(self):
        with tempfile.TemporaryDirectory() as td:
            out = mcp.do_shell({"directory": td, "command": "echo hi"})
            self.assertFalse(out["isError"])
            self.assertIn("hi", out["content"][0]["text"])

    def test_shell_fail(self):
        with tempfile.TemporaryDirectory() as td:
            out = mcp.do_shell({"directory": td, "command": "exit 3"})
            self.assertTrue(out["isError"])

    def test_shell_reject(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(mcp.do_shell({"directory": td, "command": ""})["isError"])
            self.assertTrue(mcp.do_shell({"directory": "relative", "command": "echo hi"})["isError"])

    def test_bootstrap(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            mcp.BOOTSTRAP_FILE = tmp / "bootstrap.json"
            try:
                e = mcp.add_bootstrap(str(tmp), "echo boot-ok", 10)
                self.assertEqual(e["id"], "b1")
                # 同じ内容は重複登録せず更新だけ
                e2 = mcp.add_bootstrap(str(tmp), "echo boot-ok", 20)
                self.assertEqual(e2["id"], "b1")
                self.assertEqual(len(mcp.load_bootstrap()), 1)
                out = mcp.handle_request({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                          "params": {"name": "list_bootstrap", "arguments": {}}})
                self.assertIn("b1", out["result"]["content"][0]["text"])
                results = mcp.run_bootstrap_now()
                self.assertEqual(len(results), 1)
                self.assertTrue(results[0]["ok"])
                self.assertIn("boot-ok", results[0]["output"])
                self.assertTrue(mcp.remove_bootstrap("b1"))
                self.assertEqual(mcp.load_bootstrap(), [])
                self.assertFalse(mcp.remove_bootstrap("b1"))
            finally:
                import os as _os
                mcp.BOOTSTRAP_FILE = (Path(_os.environ.get("XDG_CONFIG_HOME", "").strip()
                                           or (Path.home() / ".config")) / "baton" / "bootstrap.json")


if __name__ == "__main__":
    unittest.main()
