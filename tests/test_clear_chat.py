import importlib.machinery
import importlib.util
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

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


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


def make_handler():
    handler = object.__new__(baton.Handler)
    handler.server = SimpleNamespace(directory="/tmp")
    return handler


class ClearSessionServerTest(unittest.TestCase):
    def test_clears_from_oldest_user_without_files(self):
        orig_fetch = baton.fetch_session_messages
        orig_request = baton.oc_request
        orig_drop = baton.message_cache_drop
        calls = []
        dropped = []
        # 上流の並びは新しい順。一番古い user 発言を境界にする。
        baton.fetch_session_messages = lambda sid, limit: [
            {"id": "msg_u2", "type": "user"},
            {"id": "msg_a2", "type": "assistant"},
            {"id": "msg_u1", "type": "user"},
            {"id": "msg_a1", "type": "assistant"},
        ]
        baton.oc_request = lambda method, path, body=None, timeout=120: (
            calls.append((method, path, body)) or {})
        baton.message_cache_drop = lambda sid: dropped.append(sid)
        try:
            out = make_handler().clear_session("ses_1")
        finally:
            baton.fetch_session_messages = orig_fetch
            baton.oc_request = orig_request
            baton.message_cache_drop = orig_drop
        self.assertTrue(out["ok"])
        self.assertEqual(calls, [
            ("POST", "/api/session/ses_1/revert/stage",
             {"messageID": "msg_u1", "files": False}),
            ("POST", "/api/session/ses_1/revert/commit", {}),
        ])
        self.assertEqual(dropped, ["ses_1"])

    def test_no_messages_is_conflict(self):
        orig_fetch = baton.fetch_session_messages
        baton.fetch_session_messages = lambda sid, limit: [
            {"id": "msg_a1", "type": "assistant"}]
        try:
            with self.assertRaises(baton.RelayError) as ctx:
                make_handler().clear_session("ses_1")
        finally:
            baton.fetch_session_messages = orig_fetch
        self.assertEqual(ctx.exception.status, 409)

    def test_invalid_session_id(self):
        with self.assertRaises(baton.RelayError):
            make_handler().clear_session("bad id")


class ClearChatWiringTest(unittest.TestCase):
    def test_menu_button(self):
        self.assertIn(
            '<button id="clear-chat" class="secondary danger" disabled '
            'title="この会話の発言をすべて消して空にする">会話をクリア</button>',
            SOURCE)
        # セッション未選択では押せない。
        self.assertIn('"remove", "clear-chat", "send"', SOURCE)
        self.assertIn('$("clear-chat").onclick = clearChat;', SOURCE)
        self.assertIn('"ui:clear-chat": "会話クリア"', SOURCE)
        self.assertIn('"archive", "clear-chat"', SOURCE)

    def test_calls_clear_endpoint(self):
        self.assertIn('api("/sessions/" + sid + "/clear"', SOURCE)
        self.assertIn("このセッションの会話履歴をすべて削除して空にしますか？", SOURCE)
        self.assertIn("実行中は会話をクリアできません", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ClearChatGuardTest(unittest.TestCase):
    def test_running_blocks_clear(self):
        script = extract("lockButton") + extract("clearChat") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const statuses = [];
globalThis.setStatus = (t) => statuses.push(t);
globalThis.state = { current: { id: "s" } };
globalThis.isActiveNow = () => true;
let apiCalls = 0;
let confirmed = 0;
globalThis.confirm = () => { confirmed += 1; return true; };
globalThis.api = async () => { apiCalls += 1; return {}; };
globalThis.$ = () => ({ disabled: false, textContent: "" });
(async () => {
  await clearChat();
  check("status", statuses, ["実行中は会話をクリアできません。停止してから行ってください"]);
  check("no-api", apiCalls, 0);
  check("no-confirm", confirmed, 0);
  console.log("clearguard OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("clearguard OK", result.stdout)

    def test_confirmed_clear(self):
        script = extract("lockButton") + extract("clearChat") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const calls = [];
let loadMsgs = 0;
let loadSess = 0;
const btn = { disabled: false, textContent: "会話をクリア" };
globalThis.state = { current: { id: "s" } };
globalThis.isActiveNow = () => false;
globalThis.confirm = () => true;
globalThis.$ = () => btn;
globalThis.setStatus = () => {};
globalThis.fail = () => {};
globalThis.api = async (path, opts) => { calls.push([path, opts && opts.method]); return {}; };
globalThis.loadMessages = async () => { loadMsgs += 1; };
globalThis.loadSessions = async () => { loadSess += 1; };
(async () => {
  const first = clearChat();
  const second = clearChat();
  await first;
  await second;
  check("calls", calls, [["/sessions/s/clear", "POST"]]);
  check("loadMsgs", loadMsgs, 1);
  check("loadSess", loadSess, 1);
  console.log("clearok OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("clearok OK", result.stdout)

    def test_confirm_cancel_does_nothing(self):
        script = extract("lockButton") + extract("clearChat") + r'''
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual)); process.exit(1);
  }
}
const statuses = [];
globalThis.setStatus = (t) => statuses.push(t);
globalThis.state = { current: { id: "s" } };
globalThis.isActiveNow = () => false;
let apiCalls = 0;
globalThis.confirm = () => false;
globalThis.api = async () => { apiCalls += 1; return {}; };
globalThis.$ = () => ({ disabled: false, textContent: "" });
(async () => {
  await clearChat();
  check("no-api", apiCalls, 0);
  check("no-status", statuses, []);
  console.log("clearcancel OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("clearcancel OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
