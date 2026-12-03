import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ListModelsTest(unittest.TestCase):
    def setUp(self):
        orig = baton.MODELS_FILE
        tmp = tempfile.TemporaryDirectory()
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, baton, "MODELS_FILE", orig)

    def patch(self, models, config=None):
        orig = baton.oc_request

        def fake(method, path, body=None, timeout=120):
            if path == "/api/config":
                return config if config is not None else []
            if path == "/api/model":
                return {"data": models}
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig)

    def test_mapping_and_skip_invalid(self):
        self.patch([
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p1", "id": "", "name": "bad"},
            {"nope": True},
            {"providerID": "p2", "id": "m2"},
        ])
        out = baton.list_models()
        self.assertEqual(out["models"], [
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p2", "id": "m2", "name": "m2"}
        ])

    def test_skip_disabled_and_deprecated(self):
        self.patch([
            {"providerID": "p1", "id": "on", "name": "On", "enabled": True,
             "status": "active"},
            {"providerID": "p1", "id": "off", "name": "Off", "enabled": False,
             "status": "active"},
            {"providerID": "p1", "id": "old", "name": "Old", "enabled": True,
             "status": "deprecated"},
            {"providerID": "p1", "id": "plain", "name": "Plain"},
        ])
        out = baton.list_models()
        self.assertEqual([m["id"] for m in out["models"]], ["on", "plain"])

    def test_skip_config_disabled(self):
        # 設定画面の無効化は /api/config に disabled:true として入る。
        # /api/model 側は enabled:true のままなので、設定を見て除外する。
        self.patch(
            [
                {"providerID": "opencode", "id": "keep", "name": "Keep",
                 "enabled": True, "status": "active"},
                {"providerID": "opencode", "id": "hide", "name": "Hide",
                 "enabled": True, "status": "active"},
            ],
            config=[
                {"type": "document", "info": {"providers": {"opencode": {
                    "models": {"hide": {"disabled": True}}}}}},
                {"type": "directory", "path": "/tmp"},
            ],
        )
        out = baton.list_models()
        self.assertEqual([m["id"] for m in out["models"]], ["keep"])

    def test_config_reenable_wins(self):
        # 後に出たドキュメント（高優先）の disabled:false を優先する。
        self.patch(
            [{"providerID": "p1", "id": "m1", "name": "M1"}],
            config=[
                {"info": {"providers": {"p1": {"models": {"m1": {"disabled": True}}}}}},
                {"info": {"providers": {"p1": {"models": {"m1": {"disabled": False}}}}}},
            ],
        )
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_config_failure_keeps_list(self):
        orig = baton.oc_request

        def fake(method, path, body=None, timeout=120):
            if path == "/api/config":
                raise baton.RelayError("boom", 500)
            return {"data": [{"providerID": "p1", "id": "m1", "name": "M1"}]}
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig)
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def write_allow(self, value):
        baton.MODELS_FILE.write_text(json.dumps(value), encoding="utf-8")

    def test_allowlist(self):
        self.patch([
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p1", "id": "m2", "name": "M2"},
            {"providerID": "p2", "id": "m3", "name": "M3"},
        ])
        self.write_allow({"allow": ["p1/m2", "p2/m3", "p9/missing"]})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]],
                         ["m2", "m3"])

    def test_allowlist_plain_list(self):
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1"}])
        self.write_allow(["p1/m1"])
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_allowlist_empty_means_all(self):
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1"}])
        self.write_allow({"allow": []})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_allowlist_broken_means_all(self):
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1"}])
        baton.MODELS_FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])


class SessionModelTest(unittest.TestCase):
    def test_extract(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": {
            "id": "ses_1", "agent": "build",
            "model": {"providerID": "p1", "id": "m1", "variant": "default"}}}
        try:
            out = baton.session_model("ses_1")
        finally:
            baton.oc_request = orig
        self.assertEqual(out["model"]["id"], "m1")
        self.assertEqual(out["agent"], "build")


class SwitchModelTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_switch_posts_ref(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {}}
        baton.oc_request = fake
        try:
            out = self.handler().switch_session_model(
                "ses_1", {"providerID": "p1", "id": "m1"})
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_1",
                              "model": {"providerID": "p1", "id": "m1"}})
        self.assertEqual(calls[0][1], "/api/session/ses_1/model")
        self.assertEqual(calls[0][2], {"model": {"providerID": "p1", "id": "m1"}})

    def test_switch_missing(self):
        with self.assertRaises(baton.RelayError):
            self.handler().switch_session_model("ses_1", {"providerID": "p1"})

    def test_switch_bad_session(self):
        with self.assertRaises(baton.RelayError):
            self.handler().switch_session_model("bad id", {"providerID": "p1", "id": "m1"})


class ForkTest(unittest.TestCase):
    def test_fork(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"id": "ses_2"}}
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_2"})
        self.assertEqual(calls[0][1], "/api/session/ses_1/fork")

    def test_fork_no_id(self):
        orig = baton.oc_request
        baton.oc_request = lambda *a, **k: {"data": {}}
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            with self.assertRaises(baton.RelayError):
                handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig


class ModelSelectJsTest(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node is required")
    def test_placeholder_when_current_missing(self):
        import re
        import shutil
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            pattern = re.compile(r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
            match = pattern.search(source)
            self.assertIsNotNone(match, name)
            return match.group(0)

        script = fn("modelKey") + fn("fillModelSelect") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function el(tag) {
  return { tag, children: [], value: "", textContent: "", label: "", selected: false,
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const sel = el("select");
fillModelSelect(sel, [{ providerID: "p1", id: "m1", name: "M1" }], {});
check("head", [sel.children[0].tag, sel.children[0].value, sel.children[0].textContent], ["option", "", "モデル"]);
check("group", sel.children[1].label, "p1");
check("opt", [sel.children[1].children[0].value, sel.children[1].children[0].textContent], ["p1/m1", "M1"]);
check("none-selected", sel.children[1].children[0].selected, false);
const sel2 = el("select");
fillModelSelect(sel2, [{ providerID: "p1", id: "m1", name: "M1" }], { providerID: "p1", id: "m1" });
check("current-selected", sel2.children[1].children[0].selected, true);
// interleaved providers still get one section each, first-appearance order
const sel3 = el("select");
fillModelSelect(sel3, [
  { providerID: "a", id: "a1", name: "A1" },
  { providerID: "b", id: "b1", name: "B1" },
  { providerID: "a", id: "a2", name: "A2" },
  { providerID: "b", id: "b2", name: "B2" },
], {});
check("dedupe-groups", sel3.children.slice(1).map((g) => g.label), ["a", "b"]);
check("dedupe-a", sel3.children[1].children.map((o) => o.value), ["a/a1", "a/a2"]);
check("dedupe-b", sel3.children[2].children.map((o) => o.value), ["b/b1", "b/b2"]);
console.log("modelselect OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("modelselect OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
