import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ComposerSendGuardTest(unittest.TestCase):
    def test_double_send_is_ignored_and_focus_returns(self):
        script = extract("send") + r'''
function lines(value) { return String(value || "").split("\n").map((s) => s.trim()).filter(Boolean); }
const els = {
  text: { value: "hi", style: {} },
  files: { value: "" },
  urls: { value: "" },
  clip: { checked: false },
  send: { disabled: false, textContent: "送信 ↵" },
  delivery: { value: "" },
  status: { textContent: "" },
};
function $(id) { return els[id]; }
const state = { current: { id: "ses_1", active: false }, sending: false,
  hist: [], histIdx: 0, histDraft: "", jumpToBottom: false };
const localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
function usageRecord() {}
function usageRecordServer() {}
let statusText = "";
function setStatus(t) { statusText = t; }
function startBusyStatus(label, opts) { if (opts && opts.button && els[opts.button]) els[opts.button].textContent = label; }
function stopBusyStatus() {}
function fail(e) { throw new Error("unexpected fail: " + (e && e.message)); }
function clearDraft() {}
function renderAttachTags() {}
function histPush(h, t) { return [...h, t]; }
function histSave() {}
function histRecord() {}
function renderRecent() {}
function switchedMessage() { return ""; }
async function loadMessages() {}
function startPolling() {}
function isNarrowScreen() { return false; }
let focused = 0;
function focusComposer() { focused += 1; }
function runCommand() { throw new Error("should not run"); }
let pendingSeq = 0;
function newPendingId() { return "pid-" + (++pendingSeq); }
function resetPendingId() { state.pendingId = newPendingId(); }
function sendPendingId(quick) {
  if (quick || !state.pendingId) resetPendingId();
  return state.pendingId;
}
function syncComposerModel() {}
async function refreshAfterSendError() {}
let promptCalls = 0;
let resolvers = [];
function api(path, options) {
  if (path === "/prompt") {
    promptCalls += 1;
    return new Promise((resolve) => resolvers.push(resolve));
  }
  throw new Error("unexpected api " + path);
}
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
(async () => {
  const p1 = send();
  const p2 = send();
  await Promise.resolve();
  await Promise.resolve();
  check("single-flight", promptCalls, 1);
  check("btn-disabled", els.send.disabled, true);
  check("btn-label", els.send.textContent, "送信中…");
  check("flag", state.sending, true);
  resolvers.forEach((r) => r({}));
  resolvers = [];
  await p1;
  await p2;
  check("flag-reset", state.sending, false);
  check("btn-enabled", els.send.disabled, false);
  check("btn-label-restored", els.send.textContent, "送信 ↵");
  check("focused", focused, 1);
  check("status", statusText, "送信しました");
  check("hist", state.hist, ["hi"]);
  els.text.value = "hi";
  const p3 = send();
  await Promise.resolve();
  check("resend-works", promptCalls, 2);
  resolvers.forEach((r) => r({}));
  resolvers = [];
  await p3;
  check("flag-reset-2", state.sending, false);
  console.log("composer-send OK");
})().catch((e) => { console.error("FAILED: " + (e && e.stack || e)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("composer-send OK", result.stdout)


class ComposerSendWiringTest(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("sending: false", SOURCE)
        self.assertIn("if (state.sending) return;", SOURCE)
        self.assertIn('"送信中…"', SOURCE)
        self.assertIn("if (!isNarrowScreen()) focusComposer();", SOURCE)


class SelectFocusTest(unittest.TestCase):
    def test_focus_before_loading_messages(self):
        # セッションを選んだら会話の取得を待たずに入力欄へフォーカスする
        # （待つ間に打った文字が一覧ショートカットとして効かないように）。
        start = SOURCE.index("async function selectSession(")
        end = SOURCE.index("// --- mobile view", start)
        block = SOURCE[start:end]
        focus_at = block.index("if (!isNarrowScreen()) focusComposer();")
        self.assertLess(focus_at, block.index("await loadMessages("))
        self.assertEqual(block.count("focusComposer();"), 1)


if __name__ == "__main__":
    unittest.main()
