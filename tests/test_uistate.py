"""ブラウザの UI 状態（localStorage の baton-*）を baton 側に持つ。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_uistate", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_uistate", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def function_block(name):
    start = SOURCE.index("function " + name)
    end = SOURCE.index("\nfunction ", start + 1)
    return SOURCE[start:end]


class UiStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "ui-state.json"
        patches = [
            mock.patch.object(baton, "UI_STATE_FILE", self.path),
            mock.patch.object(baton, "db_enabled", return_value=False),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_apply_and_read(self):
        baton.ui_state_apply({"baton-dir": "/work", "baton-archived": "1"})
        self.assertEqual(baton.ui_state_read(), {"baton-dir": "/work", "baton-archived": "1"})

    def test_ignores_non_baton_keys_and_token(self):
        # 対象外のキーと認証情報は保存しない。
        baton.ui_state_apply({"other": "x", "baton-token": "secret", "baton-dir": "/d"})
        self.assertEqual(baton.ui_state_read(), {"baton-dir": "/d"})

    def test_removes(self):
        baton.ui_state_apply({"baton-dir": "/d", "baton-flat": "1"})
        baton.ui_state_apply({}, ["baton-flat"])
        self.assertEqual(baton.ui_state_read(), {"baton-dir": "/d"})

    def test_drops_oversized_value(self):
        big = "x" * (baton.UI_STATE_VALUE_MAX + 1)
        baton.ui_state_apply({"baton-dir": "/d", "baton-history-big": big})
        self.assertEqual(baton.ui_state_read(), {"baton-dir": "/d"})

    def test_drops_oldest_when_over_limit(self):
        with mock.patch.object(baton, "UI_STATE_KEYS_MAX", 2):
            baton.ui_state_apply({"baton-a": "1", "baton-b": "2"})
            baton.ui_state_apply({"baton-c": "3"})
        self.assertEqual(list(baton.ui_state_read()), ["baton-b", "baton-c"])

    def test_roundtrip_keeps_file(self):
        baton.ui_state_apply({"baton-dir": "/d"})
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["baton-dir"], "/d")


class UiStateRouteTest(unittest.TestCase):
    def test_routes_registered(self):
        self.assertIn("/ui-state", baton.GET_ROUTES)
        self.assertIn("/ui-state", baton.POST_ROUTES)

    def test_get_and_post_payload(self):
        sent = {}

        class Fake:
            def send_payload(self, status, payload):
                sent.update(status=status, payload=payload)

        baton.GET_ROUTES["/ui-state"](Fake(), {})
        self.assertEqual(sent["status"], 200)
        self.assertIn("state", sent["payload"])
        baton.POST_ROUTES["/ui-state"](Fake(), {"set": {"baton-dir": "/x"}, "remove": []})
        self.assertEqual(sent["payload"]["ok"], True)


class UiStateJsTest(unittest.TestCase):
    def test_patch_and_load_are_wired(self):
        # 書き込みは呼び出し元を変えずに localStorage の経路へ足す。
        self.assertIn("proto.setItem = function (key, value)", SOURCE)
        self.assertIn("uiStateQueuePut(String(key), String(value))", SOURCE)
        # 打ち間を空けて送る（打鍵の最中は束ねて、止まってから1回）。
        block = function_block("uiStateQueuePut")
        self.assertIn("clearTimeout(uiStateTimer)", block)
        self.assertIn("}, 500);", block)
        # 起動時はサーバーの状態を取り込んでから画面を組み立てる。
        init = SOURCE[SOURCE.index("(async function init() {"):]
        self.assertLess(init.index("await safe(uiStateLoad);"),
                        init.index("state.treeCollapsed = loadTreeCollapsed"))
        # タブを隠す直前に保留分を送る（visibility ハンドラに足す）。
        idx = SOURCE.index('document.addEventListener("visibilitychange"')
        self.assertIn("uiStateFlush();", SOURCE[idx:idx + 400])

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_client_logic(self):
        pattern = re.compile(r"(?:async\s+)?function\s+(uiState\w+)\([\s\S]*?\n\}\n")
        blocks = "".join(match.group(0) for match in pattern.finditer(SOURCE))
        self.assertIn("function uiStateFlush", blocks)
        script = blocks + r'''
const UI_STATE_PREFIX = "baton-";
const UI_STATE_SKIP_KEYS = ["baton-token"];
let uiStateOrigSet = null;
let uiStateQueue = null;
let uiStateTimer = null;
const UI_STATE_PREFIX_CHECKS = [
  ["baton-dir", true], ["baton-draft-ses_1", true], ["baton-read", true],
  ["baton-token", false], ["other", false], [42, false],
];
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual)
      + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
for (const [key, want] of UI_STATE_PREFIX_CHECKS) {
  check("syncable:" + key, uiStateSyncable(key), want);
}
const split = uiStateSplit({"baton-dir": "/d", "baton-token": "x", "drop": "y",
                            "baton-flat": null});
check("split", split, {set: {"baton-dir": "/d"}, remove: ["baton-flat"]});

// 送信: set/remove を JSON で POSTし、失敗したら捨てずに取り込む。
let posted = null;
async function api(path, options) {
  if (posted && posted.fail) throw new Error("offline");
  posted = {path, body: JSON.parse(options.body)};
  return {ok: true};
}
uiStateQueue = {"baton-dir": "/d2", "baton-gone": null};
await uiStateFlush();
check("flush-post", [posted.path, posted.body],
      ["/ui-state", {set: {"baton-dir": "/d2"}, remove: ["baton-gone"]}]);
check("flush-cleared", uiStateQueue, null);

posted = {fail: true};
uiStateQueue = {"baton-dir": "/d3"};
await uiStateFlush();
check("flush-kept", uiStateQueue, {"baton-dir": "/d3"});  // 送れなければ端末に残す

// 起動時: サーバーの状態を localStorage へ取り込む（baton-token は入れない）。
posted = null;
const stored = {};
const localStorage = {
  setItem: (k, v) => { stored[k] = String(v); },
  getItem: (k) => (k in stored ? stored[k] : null),
};
async function apiLoad(path) {
  return {state: {"baton-dir": "/srv", "baton-token": "nope", "baton-read": "1"}};
}
const apiForLoad = apiLoad;
await (async () => {
  const data = await apiForLoad("/ui-state");
  uiStateApplyLocal((data && data.state) || {});
})();
check("load-applied", stored, {"baton-dir": "/srv", "baton-read": "1"});

// 打ち間を空けて送る（打鍵の最中は送らず、止まってから1回に束ねる）。
uiStateQueue = null;
let debouncePosts = [];
api = async (path, options) => { debouncePosts.push(JSON.parse(options.body)); return {ok: true}; };
uiStateQueuePut("baton-dir", "/a");
await new Promise((resolve) => setTimeout(resolve, 200));
uiStateQueuePut("baton-dir", "/ab");
await new Promise((resolve) => setTimeout(resolve, 200));
uiStateQueuePut("baton-dir", "/abc");
await new Promise((resolve) => setTimeout(resolve, 700));
check("debounce-one-post", debouncePosts.length, 1);
check("debounce-latest", debouncePosts[0].set, {"baton-dir": "/abc"});
console.log("uistate OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("uistate OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
