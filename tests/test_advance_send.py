import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    )
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class AdvanceSendTest(unittest.TestCase):
    def test_quick_send_keeps_draft_and_sends_advance_text(self):
        script = extract("send") + r'''
function lines(value) { return String(value || "").split("\n").map((s) => s.trim()).filter(Boolean); }
const els = {
  text: { value: "下書きの本文", style: {} },
  files: { value: "/tmp/a.txt" },
  urls: { value: "" },
  clip: { checked: false },
  send: { disabled: false, textContent: "送信 ↵" },
  advance: { disabled: false },
  mergelesssend: { disabled: false },
  mergesend: { disabled: false },
  delivery: { value: "" },
  status: { textContent: "" },
};
function $(id) { return els[id]; }
const state = { current: { id: "ses_1", active: false }, sending: false,
  hist: [], histIdx: 0, histDraft: "下書きの本文", jumpToBottom: false };
const localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
function usageRecord() {}
function usageRecordServer() {}
let statusText = "";
function setStatus(t) { statusText = t; }
function startBusyStatus(label, opts) { if (opts && opts.button && els[opts.button]) els[opts.button].textContent = label; }
function stopBusyStatus() {}
function fail(e) { throw new Error("unexpected fail: " + (e && e.message)); }
let clearedDraft = 0;
function clearDraft() { clearedDraft += 1; }
function renderAttachTags() {}
function histPush(h, t) { return [...h, t]; }
function histSave() {}
function histRecord() {}
function renderRecent() {}
function switchedMessage() { return ""; }
async function loadMessages() {}
function startPolling() {}
function isNarrowScreen() { return false; }
function focusComposer() {}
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
let bodies = [];
function api(path, options) {
  if (path === "/prompt") {
    bodies.push(JSON.parse(options.body));
    return Promise.resolve({});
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
  const p = send("進めて");
  check("disabled-while-sending", [els.send.disabled, els.advance.disabled, els.mergelesssend.disabled, els.mergesend.disabled], [true, true, true, true]);
  await p;
  check("sent-text", bodies[0].text, "進めて");
  check("sent-files", bodies[0].files, ["/tmp/a.txt"]);
  check("draft-kept", els.text.value, "下書きの本文");
  check("draft-not-cleared", clearedDraft, 0);
  check("files-cleared", els.files.value, "");
  check("hist", state.hist, ["進めて"]);
  check("hist-draft", state.histDraft, "下書きの本文");
  check("advance-enabled", [els.advance.disabled, els.mergelesssend.disabled, els.mergesend.disabled], [false, false, false]);
  // 通常の送信は従来どおり入力欄を空にする。
  const p2 = send();
  await p2;
  check("normal-sent-text", bodies[1].text, "下書きの本文");
  check("normal-cleared", [els.text.value, clearedDraft], ["", 1]);
  check("normal-hist-draft", state.histDraft, "");
  console.log("advance-send OK");
})().catch((e) => { console.error("FAILED: " + (e && e.stack || e)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("advance-send OK", result.stdout)


class AdvanceSendWiringTest(unittest.TestCase):
    def test_button_and_handler_exist(self):
        self.assertIn('<button id="advance"', SOURCE)
        self.assertIn('$("advance").onclick', SOURCE)
        self.assertIn('send("進めて")', SOURCE)
        self.assertIn('"ui:advance"', SOURCE)

    def test_merge_button_and_handler_exist(self):
        # 「マージ」は「進めて」と同じく、本文だけを送る定型送信ボタン。
        self.assertIn('<button id="mergesend"', SOURCE)
        self.assertIn('$("mergesend").onclick', SOURCE)
        self.assertIn('send("マージ")', SOURCE)
        self.assertIn('"ui:merge-send"', SOURCE)

    def test_mergeless_button_and_handler_exist(self):
        # 「マージせずに進め」: worktree での作業を続けたいときの定型文。
        self.assertIn('<button id="mergelesssend"', SOURCE)
        self.assertIn('$("mergelesssend").onclick', SOURCE)
        self.assertIn('send("マージせずに進めて")', SOURCE)
        self.assertIn('"ui:mergeless-send"', SOURCE)
        # 送信ボタンはイベントを直接渡さない（引数にイベントが渡るため）。
        self.assertNotIn('$("send").onclick = send;', SOURCE)


if __name__ == "__main__":
    unittest.main()
