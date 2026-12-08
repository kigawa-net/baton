import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


def make_baton(tmp: Path, servers=None, raw_text=None):
    cfg_path = tmp / ".config" / "opencode" / "opencode.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if raw_text is not None:
        cfg_path.write_text(raw_text, encoding="utf-8")
    else:
        cfg_path.write_text(json.dumps({"mcp": {"servers": servers or {}}}), encoding="utf-8")

    def fake(method, path, body=None, timeout=10):
        if path == "/api/config":
            return [{"type": "document", "path": str(cfg_path), "info": {"mcp": {"servers": {}}}}]
        if path == "/api/mcp":
            return {"data": []}
        if path.startswith("/api/experimental/mcp/"):
            return None
        raise AssertionError(f"unexpected {method} {path}")

    baton.oc_request = fake
    baton.HOME = tmp
    return cfg_path


class McpValidateTest(unittest.TestCase):
    def test_name(self):
        with self.assertRaises(baton.RelayError):
            baton._check_mcp_name("bad name!")
        with self.assertRaises(baton.RelayError):
            baton._check_mcp_name("")
        baton._check_mcp_name("ok-name_1.2")

    def test_local(self):
        cfg = baton.validate_mcp_config({"type": "local", "command": ["npx", "-y", "x"]})
        self.assertEqual(cfg["command"], ["npx", "-y", "x"])
        with self.assertRaises(baton.RelayError):
            baton.validate_mcp_config({"type": "local", "command": []})
        with self.assertRaises(baton.RelayError):
            baton.validate_mcp_config({"type": "local"})

    def test_remote(self):
        cfg = baton.validate_mcp_config({"type": "remote", "url": "https://example.com/mcp"})
        self.assertEqual(cfg["url"], "https://example.com/mcp")
        with self.assertRaises(baton.RelayError):
            baton.validate_mcp_config({"type": "remote", "url": "ftp://x"})
        with self.assertRaises(baton.RelayError):
            baton.validate_mcp_config({"type": "remote"})

    def test_bad_type(self):
        with self.assertRaises(baton.RelayError):
            baton.validate_mcp_config({"type": "x"})


class McpFileTest(unittest.TestCase):
    def setUp(self):
        self._orig_home = baton.HOME
        self._orig_oc = baton.oc_request

    def tearDown(self):
        baton.HOME = self._orig_home
        baton.oc_request = self._orig_oc

    def test_jsonc_comment(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = make_baton(tmp, raw_text='{\n// comment\n"mcp": {"servers": {"a": {"type": "local", "command": ["x"]}}}\n/* block */\n}\n')
            data, path = baton.read_opencode_config()
            self.assertEqual(path, str(cfg))
            self.assertIn("a", data["mcp"]["servers"])

    def test_create_update_delete(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = make_baton(tmp, servers={})
            baton.create_mcp({"name": "s1", "config": {"type": "remote", "url": "https://example.com/mcp"}})
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertIn("s1", data["mcp"]["servers"])
            self.assertTrue((cfg.parent / "opencode.json.bak").exists())
            with self.assertRaises(baton.RelayError):
                baton.create_mcp({"name": "s1", "config": {"type": "remote", "url": "https://example.com/mcp"}})
            baton.update_mcp("s1", {"config": {"type": "remote", "url": "https://example.com/mcp2", "disabled": True}})
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertTrue(data["mcp"]["servers"]["s1"]["disabled"])
            baton.update_mcp("s1", {"newName": "s2"})
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertIn("s2", data["mcp"]["servers"])
            self.assertNotIn("s1", data["mcp"]["servers"])
            baton.delete_mcp("s2")
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertNotIn("s2", data["mcp"]["servers"])
            with self.assertRaises(baton.RelayError):
                baton.delete_mcp("nope")

    def test_routes(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            make_baton(tmp, servers={"a": {"type": "local", "command": ["x"]}})
            handler = object.__new__(baton.Handler)
            out = handler.do_GET if False else baton.list_mcp()
            self.assertEqual(len(out["servers"]), 1)
            self.assertEqual(out["servers"][0]["name"], "a")


def extract(name):
    pattern = re.compile(r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class McpJsTest(unittest.TestCase):
    def test_helpers(self):
        script = "".join(extract(n) for n in [
            "moveJoin", "moveNormalize", "newProjectOptions",
            "parseKeyValueLines", "stringifyKeyValue", "mcpStatusLabel",
        ]) + r'''
const assert = (c, m) => { if (!c) { console.error("fail:" + m); process.exit(1); } };
assert(moveJoin("/a/", "b") === "/a/b", "join");
assert(moveNormalize("/a/b/") === "/a/b", "norm");
const opts = newProjectOptions([{name:"A",directory:"/w/a"},{directory:"/w/a"}], "/w/a");
assert(opts.length === 2, "opts " + JSON.stringify(opts));
assert(parseKeyValueLines("A=1\nB=x=y").B === "x=y", "kv");
assert(stringifyKeyValue({A:"1"}) === "A=1", "str");
assert(mcpStatusLabel({status:"connected",disabled:false}) === "接続中", "status");
console.log("mcp-js OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("mcp-js OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
