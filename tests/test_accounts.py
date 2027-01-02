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
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class ModelsConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig_file = baton.MODELS_FILE
        baton.MODELS_FILE = Path(self.tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)

    def write(self, raw):
        baton.MODELS_FILE.write_text(raw, encoding="utf-8")

    def test_missing_file_is_empty(self):
        self.assertEqual(baton.load_models_file(), {})
        self.assertIsNone(baton.load_model_allowlist())
        self.assertEqual(baton.load_model_disabled(), set())

    def test_legacy_list_becomes_allow(self):
        self.write('["p1/m1", "p2/m2"]')
        self.assertEqual(baton.load_models_file(),
                         {"allow": ["p1/m1", "p2/m2"]})
        self.assertEqual(baton.load_model_allowlist(), {"p1/m1", "p2/m2"})

    def test_allow_and_disabled(self):
        self.write(json.dumps({"allow": ["p1/m1"], "disabled": ["p1/m2"]}))
        self.assertEqual(baton.load_model_allowlist(), {"p1/m1"})
        self.assertEqual(baton.load_model_disabled(), {"p1/m2"})

    def test_broken_file_is_empty(self):
        self.write("{broken")
        self.assertEqual(baton.load_models_file(), {})
        self.assertIsNone(baton.load_model_allowlist())

    def test_validate_rejects_bad_keys(self):
        # provider/id と、id 側にスラッシュを含むキーはどちらも許容。
        self.assertEqual(baton.validate_model_keys(
            ["p1/m1", "commandcode/deepseek/deepseek-v4.1-flash"], "allow"),
            ["p1/m1", "commandcode/deepseek/deepseek-v4.1-flash"])
        for bad in ["nosh", 123, ["ok/x", "bad key"], [""], ["/x"], ["x/"]]:
            with self.assertRaises(baton.RelayError, msg=repr(bad)):
                baton.validate_model_keys(bad, "allow")
        self.assertEqual(baton.validate_model_keys([" p1/m1 ", "p1/m1"], "allow"),
                         ["p1/m1"])

    def test_update_partial(self):
        self.write(json.dumps({"allow": ["p1/m1"], "disabled": ["p1/m2"]}))
        out = baton.update_models_config({"disabled": ["p1/m3"]})
        self.assertEqual(out["config"], {"allow": ["p1/m1"], "disabled": ["p1/m3"]})
        self.assertEqual(baton.load_models_file()["allow"], ["p1/m1"])

    def test_update_rejects_unknown_and_empty(self):
        with self.assertRaises(baton.RelayError):
            baton.update_models_config({"nope": []})
        with self.assertRaises(baton.RelayError):
            baton.update_models_config({})
        with self.assertRaises(baton.RelayError):
            baton.update_models_config({"allow": "p1/m1"})
        with self.assertRaises(baton.RelayError):
            baton.update_models_config({"allow": ["bad key"]})


class ListModelsAllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig_file = baton.MODELS_FILE
        self.orig_oc = baton.oc_request
        baton.MODELS_FILE = Path(self.tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)

    def patch(self, models, config=None, models_file=None):
        if models_file is not None:
            baton.MODELS_FILE.write_text(json.dumps(models_file), encoding="utf-8")

        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": models}
            if path == "/api/config":
                return config if config is not None else []
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake

    def test_all_models_marks_allowed_and_disabled(self):
        self.patch([
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p1", "id": "m2", "name": "M2"},
            {"providerID": "p2", "id": "m3", "name": "M3"},
        ], models_file={"allow": ["p1/m1"], "disabled": ["p1/m2"]})
        out = baton.list_models(all_models=True)["models"]
        self.assertEqual([(m["providerID"], m["id"]) for m in out],
                         [("p1", "m1"), ("p1", "m2"), ("p2", "m3")])
        self.assertEqual([m.get("allowed") for m in out], [True, False, False])
        self.assertEqual([m.get("disabled") for m in out], [False, True, False])

    def test_filtered_still_hides_disabled(self):
        self.patch(
            [{"providerID": "p1", "id": "m1"}, {"providerID": "p1", "id": "m2"}],
            models_file={"allow": ["p1/m1", "p1/m2"], "disabled": ["p1/m2"]})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])


class AccountsTest(unittest.TestCase):
    PROVIDERS = {"data": [
        {"id": "p1", "name": "Prov One", "integrationID": "p1"},
        {"id": "p2", "name": "Prov Two"},
        {"id": "p3", "name": "No Integration", "integrationID": "ghost"},
    ]}
    INTEGRATIONS = {"data": [
        {"id": "p1", "name": "Prov One",
         "methods": [{"type": "key", "label": "API key"},
                     {"type": "env", "names": ["P1_KEY"]}]},
        {"id": "p2", "name": "Prov Two",
         "methods": [{"type": "env", "names": ["P2_KEY"]}]},
    ]}
    CREDENTIALS = {"data": [
        {"id": "cred_abc123", "integrationID": "p1", "label": "main",
         "active": True, "value": {"type": "key", "key": "sk-secret1234"}},
        {"id": "cred_def456", "integrationID": "p1", "label": "old",
         "active": False, "value": {"type": "key", "key": "sk-other9999"}},
        {"id": "cred_ghi789", "integrationID": "p1", "label": "oauth",
         "active": False, "value": {"type": "oauth",
                                    "metadata": {"email": "a@b.c"}}},
    ]}

    def setUp(self):
        self.orig_oc = baton.oc_request
        self.calls = []
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        # アカウントの正本は実ファイル・実 DB を触らない。
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig_accounts = baton.ACCOUNTS_FILE
        baton.ACCOUNTS_FILE = Path(self.tmp.name) / "accounts.json"
        self.addCleanup(setattr, baton, "ACCOUNTS_FILE", self.orig_accounts)

    def patch(self, providers=None, integrations=None, credentials=None):
        providers = providers if providers is not None else self.PROVIDERS
        integrations = integrations if integrations is not None else self.INTEGRATIONS
        credentials = credentials if credentials is not None else self.CREDENTIALS

        def fake(method, path, body=None, timeout=120):
            self.calls.append((method, path, body))
            if path == "/api/provider":
                return providers
            if path == "/api/integration":
                return integrations
            if path == "/api/credential":
                if method == "GET":
                    return credentials
                return {"data": {"id": "cred_new1", "integrationID": "p1",
                                 "label": body.get("label"), "active": True}}
            if path == "/api/credential/cred_new1/activate":
                return {"data": {}}
            if path.startswith("/api/credential/"):
                return None
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake

    def test_list_skips_missing_integration(self):
        self.patch()
        out = baton.list_accounts()["accounts"]
        self.assertEqual([a["providerID"] for a in out], ["p1", "p2"])
        self.assertEqual(out[0]["credentials"][0]["label"], "main")
        self.assertTrue(out[0]["credentials"][0]["active"])
        self.assertEqual(out[1]["credentials"], [])

    def test_non_provider_integration_is_addable(self):
        # /api/provider に出ない接続先（commandcode）は addable で返し、
        # 認証が入ったら通常の accounts に移る。MCP の OAuth だけの接続先は出さない。
        integrations = {"data": self.INTEGRATIONS["data"] + [
            {"id": "commandcode", "name": "CommandCode",
             "methods": [{"type": "key"}, {"type": "env", "names": ["CC_KEY"]}]},
            {"id": "mcp_x", "name": "x", "methods": [{"type": "oauth"}]},
        ]}
        self.patch(integrations=integrations)
        out = baton.list_accounts()
        self.assertEqual([a["integrationID"] for a in out["addable"]], ["commandcode"])
        self.assertNotIn("commandcode", [a["providerID"] for a in out["accounts"]])
        creds = {"data": self.CREDENTIALS["data"] + [
            {"id": "cred_cc1", "integrationID": "commandcode", "label": "cc",
             "active": True, "value": {"type": "key", "key": "sk-cc-zzzz"}}]}
        self.patch(integrations=integrations, credentials=creds)
        out = baton.list_accounts()
        self.assertEqual(out["addable"], [])
        cc = [a for a in out["accounts"] if a["providerID"] == "commandcode"]
        self.assertEqual(len(cc), 1)
        self.assertEqual(cc[0]["credentials"][0]["preview"], "…zzzz")
        self.assertNotIn("sk-cc-zzzz", json.dumps(out))

    def test_secret_never_returned(self):
        self.patch()
        raw = json.dumps(baton.list_accounts(), ensure_ascii=False)
        self.assertNotIn("sk-secret1234", raw)
        self.assertNotIn("sk-other9999", raw)
        self.assertNotIn("refresh", raw)
        # 末尾4文字のヒントだけは出す。
        self.assertIn("…1234", raw)
        self.assertIn("a@b.c", raw)

    def test_create_sends_key_and_activates(self):
        self.patch()
        out = baton.create_account({"integrationID": "p1", "label": "new",
                                    "key": "sk-fresh"})
        self.assertTrue(out["credential"]["id"].startswith("cred_b"))
        post = [c for c in self.calls if c[1] == "/api/credential" and c[0] == "POST"][0]
        self.assertEqual(post[2]["value"], {"type": "key", "key": "sk-fresh"})
        self.assertTrue(post[2]["activate"])
        self.assertEqual(post[2]["label"], "new")
        # 正本（baton 側）に保存され、一覧はそこから返る。
        stored = baton._accounts_store_load()
        self.assertEqual([(c["integrationID"], c["label"], c["active"]) for c in stored],
                         [("p1", "main", False), ("p1", "old", False), ("p1", "new", True)])
        self.assertNotIn("sk-fresh", json.dumps(out))

    def test_create_validation(self):
        self.patch()
        for bad in [{}, {"integrationID": "p1"}, {"integrationID": "", "key": "x"},
                    {"integrationID": "p1", "key": "  "},
                    {"integrationID": "p1", "key": "x" * 5000},
                    {"integrationID": "p1", "key": "x", "label": "y" * 200}]:
            with self.assertRaises(baton.RelayError, msg=repr(bad)):
                baton.create_account(bad)

    def test_activate_and_delete_ids(self):
        self.patch()
        baton.activate_account("cred_abc123")
        self.assertIn(("POST", "/api/credential/cred_abc123/activate", None),
                      self.calls)
        baton.delete_account("cred_abc123")
        self.assertIn(("DELETE", "/api/credential/cred_abc123", None), self.calls)
        for bad in ["", "abc", "cred_bad id", "../x", "cred_abc123/../../y"]:
            with self.assertRaises(baton.RelayError, msg=repr(bad)):
                baton.activate_account(bad)
            with self.assertRaises(baton.RelayError, msg=repr(bad)):
                baton.delete_account(bad)


class HandlerRouteTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_models_config_module_function(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        orig = baton.MODELS_FILE
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", orig)
        out = baton.update_models_config({"allow": ["p1/m1"]})
        self.assertEqual(out["config"], {"allow": ["p1/m1"]})
        self.assertEqual(baton.load_models_file(), {"allow": ["p1/m1"]})


class AccountsPanelJsTest(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node is required")
    def test_retype_keeps_pending_input(self):
        """再描画のとき、入力途中の API キーと名前を引き継ぐ。"""
        import re
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            match = re.compile(
                r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
            ).search(source)
            self.assertIsNotNone(match, name)
            return match.group(0)

        script = (
            fn("renderAccountsPanel") + fn("accountRow") + fn("addableRow") + fn("credRow")
            + fn("addCredRow") + r'''
const ACCOUNTS = [{
  providerID: "p1", name: "Prov", integrationID: "p1", activation: "auto",
  methods: [{ type: "key", label: "API key" }],
  credentials: [{ id: "cred_1", label: "main", active: true, type: "key", preview: "…a1b2" }],
}];
const box = { children: [], textContent: "",
  appendChild(c) { this.children.push(c); return c; },
  querySelectorAll() { return []; } };
function $(id) { return id === "cfg-accounts" ? box : null; }
let cfgAccounts = ACCOUNTS;
let cfgAddable = [];
function el(tag) {
  return { tag, children: [], value: "", textContent: "", type: "", placeholder: "",
    className: "", disabled: false, title: "", autocomplete: "",
    appendChild(c) { this.children.push(c); return c; },
    querySelectorAll(sel) { return sel === ".keyrow input" ? this._inputs || [] : []; } };
}
globalThis.document = { createElement: (tag) => el(tag) };

// 1回目: 空欄で描画
renderAccountsPanel();
const row1 = box.children[0];
const wrap1 = row1.children.find((c) => c.className === "keyrow");
const inputs1 = wrap1.children.filter((c) => c.tag === "input");
inputs1[0].value = "my-name";
inputs1[1].value = "sk-secret-value";

// 2回目: 引き継いだ値で描画される
const pending = { p1: [inputs1[0].value, inputs1[1].value] };
box.children = [];
cfgAccounts = ACCOUNTS;
for (const account of cfgAccounts) box.appendChild(accountRow(account, pending[account.providerID]));
const wrap2 = box.children[0].children.find((c) => c.className === "keyrow");
const inputs2 = wrap2.children.filter((c) => c.tag === "input");
if (inputs2[0].value !== "my-name" || inputs2[1].value !== "sk-secret-value") {
  console.error("pending input lost: " + JSON.stringify([inputs2[0].value, inputs2[1].value]));
  process.exit(1);
}
// pending が無いときは空欄
const wrap3 = accountRow(ACCOUNTS[0], undefined).children.find((c) => c.className === "keyrow");
const inputs3 = wrap3.children.filter((c) => c.tag === "input");
if (inputs3[0].value !== "" || inputs3[1].value !== "") {
  console.error("expected empty inputs"); process.exit(1);
}
// 既存アカウントは末尾4文字のヒントだけを表示する（生値は credential に無い）
const credsBox = box.children[0].children.find((c) => c.className === "acct-creds");
const credText = JSON.stringify(credsBox);
if (!credText.includes("…a1b2") || credText.includes("sk-secret")) {
  console.error("credential preview wrong: " + credText.slice(0, 300));
  process.exit(1);
}
console.log("acctpanel OK");
'''
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("acctpanel OK", result.stdout)

    @unittest.skipUnless(__import__("shutil").which("node"), "node is required")
    def test_add_clears_input_only_on_success(self):
        """追加に成功したら入力を空にする（二重登録防止）。失敗時は残す。"""
        import re
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            match = re.compile(
                r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
            ).search(source)
            self.assertIsNotNone(match, name)
            return match.group(0)

        script = fn("addCredRow") + r'''
const ACCOUNT = { providerID: "p1", name: "Prov", integrationID: "p1",
  methods: [{ type: "key", label: "API key" }], credentials: [] };
function el(tag) {
  return { tag, children: [], value: "", type: "", placeholder: "", className: "",
    disabled: false, textContent: "", autocomplete: "",
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
let posted = null;
let reloads = 0;
globalThis.api = async (path, opts) => { posted = JSON.parse(opts.body); return {}; };
globalThis.usageRecordServer = () => {};
globalThis.loadAccountsPanel = async () => { reloads++; };
globalThis.configStatus = () => {};

async function run(fail) {
  posted = null; reloads = 0;
  const wrap = addCredRow(ACCOUNT, ACCOUNT.methods[0], null);
  const inputs = wrap.children.filter((c) => c.tag === "input");
  const button = wrap.children.find((c) => c.tag === "button");
  inputs[0].value = "my-name";
  inputs[1].value = "sk-live-key";
  if (fail) globalThis.api = async () => { throw new Error("boom"); };
  else globalThis.api = async (path, opts) => { posted = JSON.parse(opts.body); return {}; };
  await button.onclick();
  return { inputs, button, posted, reloads };
}

(async () => {
  const ok = await run(false);
  if (!ok.posted || ok.posted.key !== "sk-live-key" || ok.posted.label !== "my-name") {
    console.error("wrong payload: " + JSON.stringify(ok.posted)); process.exit(1);
  }
  if (ok.inputs[0].value !== "" || ok.inputs[1].value !== "") {
    console.error("inputs not cleared on success: " +
      JSON.stringify([ok.inputs[0].value, ok.inputs[1].value])); process.exit(1);
  }
  if (ok.reloads !== 1) { console.error("panel not reloaded"); process.exit(1); }

  const bad = await run(true);
  if (bad.inputs[1].value !== "sk-live-key") {
    console.error("inputs cleared on failure"); process.exit(1);
  }
  if (bad.button.disabled) { console.error("button stayed disabled"); process.exit(1); }
  if (bad.reloads !== 0) { console.error("reloaded on failure"); process.exit(1); }
  console.log("addclear OK");
})();
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("addclear OK", result.stdout)

    @unittest.skipUnless(__import__("shutil").which("node"), "node is required")
    def test_filter_finds_addable_provider(self):
        """絞り込みで accounts に無いプロバイダ（commandcode）を探しても追加欄が出る。"""
        import re
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            match = re.compile(
                r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
            ).search(source)
            self.assertIsNotNone(match, name)
            return match.group(0)

        script = (
            fn("renderAccountsPanel") + fn("accountRow") + fn("addableRow")
            + fn("credRow") + fn("addCredRow") + r'''
const box = { children: [], textContent: "",
  appendChild(c) { this.children.push(c); return c; },
  querySelectorAll() { return []; } };
function $(id) { return id === "cfg-accounts" ? box : null; }
const cfgAccounts = [{ providerID: "p1", name: "Prov", integrationID: "p1",
  activation: "", methods: [{ type: "key", label: "API key" }], credentials: [] }];
const cfgAddable = [{ integrationID: "commandcode", name: "CommandCode",
  methods: [{ type: "key", label: "API key" }] }];
function cfgFilter() { return "commandcode"; }
function el(tag) {
  return { tag, children: [], value: "", textContent: "", type: "", placeholder: "",
    className: "", disabled: false, title: "", autocomplete: "", id: "",
    appendChild(c) { this.children.push(c); return c; },
    querySelectorAll(sel) { return sel === ".keyrow input" ? this._inputs || [] : []; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
globalThis.usageRecordServer = () => {};
globalThis.api = async () => ({});
globalThis.loadAccountsPanel = async () => {};
globalThis.configStatus = () => {};
renderAccountsPanel();
const row = box.children[0];
if (!row || !JSON.stringify(row).includes("commandcode")) {
  console.error("addable row missing: " + JSON.stringify(box).slice(0, 300));
  process.exit(1);
}
const keyrow = (row.children[row.children.length - 1]).children.find(
  (c) => c.className === "keyrow");
if (!keyrow) {
  console.error("key input not shown: " + JSON.stringify(row.children.map((c) => c.className)));
  process.exit(1);
}
console.log("addablefilter OK");
'''
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("addablefilter OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
