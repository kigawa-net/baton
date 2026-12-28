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
class SendErrorUiTest(unittest.TestCase):
    def test_failure_paths(self):
        script = extract("send") + extract("refreshAfterSendError") + r'''
function lines(value) { return String(value || "").split("\n").map((s) => s.trim()).filter(Boolean); }
const els = {
  text: { value: "本文", style: {} },
  files: { value: "" },
  urls: { value: "" },
  clip: { checked: false },
  send: { disabled: false, textContent: "送信 ↵" },
  advance: { disabled: false },
  delivery: { value: "" },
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
let failedWith = undefined;
function fail(e) { failedWith = e; }
let clearedDraft = 0;
function clearDraft() { clearedDraft += 1; }
function renderAttachTags() {}
function histPush(h, t) { return [...h, t]; }
function histSave() {}
function histRecord() {}
function renderRecent() {}
function switchedMessage() { return ""; }
let polled = 0;
function startPolling() { polled += 1; }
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
let modelSyncs = 0;
function syncComposerModel() { modelSyncs += 1; }
// シナリオごとに差し替える
let promptResult = Promise.resolve({});
let loadResult = Promise.resolve({});
let promptBodies = [];
let loadOpts = [];
async function api(path, options) {
  if (path === "/prompt") {
    promptBodies.push(JSON.parse(options.body));
    return promptResult;
  }
  throw new Error("unexpected api " + path);
}
async function loadMessages(opts) { loadOpts.push(opts || null); return loadResult; }
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
(async () => {
  // 1) 成功: pendingId を送り、表示の更新まで終わってからポーリングを再開する。
  await send();
  check("success-status", statusText, "送信しました");
  check("success-pendingid", typeof promptBodies[0].pendingId, "string");
  check("success-polled", polled, 1);
  check("success-new-id", state.pendingId !== promptBodies[0].pendingId, true);
  // 送信直後の表示更新は末尾のポーリング経路（全件取得を待たない）。
  check("success-load-opts", loadOpts[0], {poll: true});

  // 2) タイムアウト: 「失敗」と出さず、送信済みの可能性と会話の確認を案内する。
  //    下書きは残し、pendingId も引き継ぐ（送り直しが同じ送信になる）。
  statusText = ""; polled = 0; failedWith = undefined; clearedDraft = 0;
  els.text.value = "本文";
  promptResult = Promise.reject(Object.assign(new Error("タイムアウトしました（サーバー無応答）"), {timeout: true}));
  const sentId = state.pendingId;
  await send();
  check("timeout-not-fail", failedWith, undefined);
  check("timeout-status", statusText.includes("結果が確認できません"), true);
  check("timeout-status-sent", statusText.includes("送信済みのことがあります"), true);
  check("timeout-draft-kept", [els.text.value, clearedDraft], ["本文", 0]);
  check("timeout-id-kept", state.pendingId, sentId);
  check("timeout-refresh", modelSyncs > 0, true);

  // 3) 通常の失敗: fail() で伝え、表示は取り直す。
  statusText = ""; failedWith = undefined; modelSyncs = 0;
  promptResult = Promise.reject(new Error("boom"));
  await send();
  check("fail-reported", failedWith && failedWith.message, "boom");
  check("fail-refresh", modelSyncs, 1);
  check("fail-draft-kept", els.text.value, "本文");

  // 4) 送信は成功したが表示の更新が失敗: 「失敗」と出さない（送り直し防止）。
  statusText = ""; failedWith = undefined; polled = 0;
  promptResult = Promise.resolve({});
  loadResult = Promise.reject(new Error("boom"));
  await send();
  check("refresh-fail-not-fail", failedWith, undefined);
  check("refresh-fail-status", statusText.includes("送信は完了しました"), true);
  check("refresh-fail-detail", statusText.includes("boom"), true);
  check("refresh-fail-polled", polled, 1);
  check("refresh-fail-cleared", [els.text.value, clearedDraft], ["", 1]);

  // 5) 停止中の送信待ち: 起動中は予告せず、通常の送信と同じ表示にする。
  //    本文は送信済みとして消し、ID も新しくする（内容はポーリングが自動で更新）。
  statusText = ""; polled = 0; clearedDraft = 0;
  els.text.value = "停止中の本文";
  promptResult = Promise.resolve({queued: true, queueID: "queue-1", sessionID: "ses_1"});
  const queuedId = state.pendingId;
  await send();
  check("queued-status", statusText, "送信しました");
  check("queued-cleared", [els.text.value, clearedDraft], ["", 1]);
  check("queued-new-id", state.pendingId !== queuedId, true);
  check("queued-polled", polled, 1);
  check("queued-no-reload", statusText.includes("表示の更新に失敗"), false);

  console.log("send-error-ui OK");
})().catch((e) => { console.error("FAILED: " + (e && e.stack || e)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("send-error-ui OK", result.stdout)


class SendErrorUiWiringTest(unittest.TestCase):
    def test_wiring(self):
        # 送信は pendingId を付ける（二重防止。サーバーは受理済みに同じ応答を返す）。
        self.assertIn("payload.pendingId = pendingId;", SOURCE)
        self.assertIn("function sendPendingId(quick)", SOURCE)
        # タイムアウトは結果未確認として案内する（「失敗」と出して送り直させない）。
        self.assertIn("送信の結果が確認できません（タイムアウト）", SOURCE)
        # 表示の更新の失敗は「失敗」と出さない。
        self.assertIn("送信は完了しました（表示の更新に失敗: ", SOURCE)
        # 失敗のあとも表示を取り直す（実行中バー・モデル表示のずれを防ぐ）。
        self.assertIn("async function refreshAfterSendError()", SOURCE)
        self.assertIn("fail(error);\n      // 実行中の表示やモデル表示が送信前のまま残らないよう、表示を取り直す。", SOURCE)
        # エラーのあとの表示取り直しでモデル表示も合わせる。
        self.assertIn("refreshAfterSendError();\n    } else {\n      fail(error);", SOURCE)


if __name__ == "__main__":
    unittest.main()
