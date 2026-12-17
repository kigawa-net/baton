import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- row advance (shared, testable) ---"
END = "// --- /row advance ---"

STUBS = (
    "function isActiveNow(session) { return !!session.active; }\n"
)

HARNESS = r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
let statusText = "";
function setStatus(t) { statusText = t; }
function fail(e) { throw new Error("unexpected fail: " + (e && e.message)); }
function usageRecord() {}
function usageRecordServer() {}
const localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
let bodies = [];
let sessionReloads = 0;
async function loadSessions() { sessionReloads += 1; }
function api(path, options) {
  if (path === "/prompt") {
    bodies.push(JSON.parse(options.body));
    return Promise.resolve({});
  }
  throw new Error("unexpected api " + path);
}
const els = { delivery: { value: "" } };
function $(id) { return els[id]; }
const s = (id, active) => ({ id, active });
'''


@unittest.skipUnless(shutil.which("node"), "node is required")
class AdvancePayloadTest(unittest.TestCase):
    def test_payload(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        # advancePayloadFor のみを取り出す（isActiveNow はスタブに置き換える）。
        fn = block[block.index("function advancePayloadFor"):block.index("async function sendSessionRow")]
        script = STUBS + fn + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const s = (id, active) => ({ id, active });
check("idle", advancePayloadFor(s("s1", false), ""), { text: "進めて", sessionID: "s1" });
check("running-queues", advancePayloadFor(s("s2", true), ""), { text: "進めて", sessionID: "s2", delivery: "queue" });
check("explicit-delivery", advancePayloadFor(s("s3", true), "now"), { text: "進めて", sessionID: "s3", delivery: "now" });
check("explicit-empty", advancePayloadFor(s("s4", false), ""), { text: "進めて", sessionID: "s4" });
check("merge-text", advancePayloadFor(s("s5", false), "", "マージ"), { text: "マージ", sessionID: "s5" });
check("merge-running", advancePayloadFor(s("s6", true), "", "マージ"), { text: "マージ", sessionID: "s6", delivery: "queue" });
console.log("rowadv OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rowadv OK", result.stdout)

    def test_row_send_restores_button_label(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = STUBS + HARNESS + block + r'''
function btn() { return { disabled: false, textContent: "" }; }
(async () => {
  // 「進め」ボタン: 送信中は「…」、成功で「✓」、1200ms 後に元のラベルへ戻る。
  const b1 = btn(); b1.textContent = "進め";
  const p1 = advanceSessionRow(s("s1", false), b1);
  check("sending-label", [b1.disabled, b1.textContent], [true, "…"]);
  await p1;
  check("done-label", b1.textContent, "✓");
  await new Promise((r) => setTimeout(r, 1250));
  check("restored-label", [b1.disabled, b1.textContent], [false, "進め"]);
  check("status", statusText, "「進めて」を送りました: s1");
  check("bodies1", bodies.map((b) => b.text), ["進めて"]);
  check("reload", sessionReloads, 1);
  // 「マージ」ボタン: 本文だけが違い、復元ラベルは「マージ」。
  const b2 = btn(); b2.textContent = "マージ";
  await mergeSessionRow(s("s2", false), b2);
  await new Promise((r) => setTimeout(r, 1250));
  check("merge-body", bodies.map((b) => b.text), ["進めて", "マージ"]);
  check("merge-restored", b2.textContent, "マージ");
  check("merge-status", statusText, "「マージ」を送りました: s2");
  // 実行中のセッションへの行送信はキュー。
  await mergeSessionRow(s("s3", true), null);
  check("queue-delivery", bodies[2].delivery, "queue");
  console.log("rowsend OK");
})().catch((e) => { console.error("FAILED: " + (e && e.stack || e)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rowsend OK", result.stdout)


class RowAdvanceWiringTest(unittest.TestCase):
    def test_row_button(self):
        # 一括「進めて」スイープ（select→進めてを数秒間隔で繰り返す実測）のため、
        # 行から直接送れるボタンを出す。実行中のセッションには出さない。
        self.assertIn('advBtn.className = "sessionadvance secondary";', SOURCE)
        self.assertIn('advBtn.textContent = "進め";', SOURCE)
        # 回答待ち（❓）の行は質問に答えるべきなので、進めてボタンを出さない。
        self.assertIn("if (!flags.active && !flags.pending) {", SOURCE)
        self.assertIn("advanceSessionRow(session, advBtn);", SOURCE)
        # クリックが行の選択と競合しないように stopPropagation する。
        self.assertIn("event.stopPropagation();", SOURCE)

    def test_row_merge_button(self):
        # 「マージ」も行から送れる（git のマージは実行せず、本文として送る）。
        self.assertIn('mgBtn.className = "sessionmerge secondary";', SOURCE)
        self.assertIn('mgBtn.textContent = "マージ";', SOURCE)
        self.assertIn("mergeSessionRow(session, mgBtn);", SOURCE)
        self.assertIn('mgBtn.title = "このセッションに「マージ」を送る（開かずに送れます）";', SOURCE)

    def test_delivery_and_labels(self):
        self.assertIn('advancePayloadFor(session, ($("delivery") || {}).value || "", text)', SOURCE)
        self.assertIn('"ui:row-advance": "行から「進めて」"', SOURCE)
        self.assertIn('"ui:row-merge": "行から「マージ」"', SOURCE)

    def test_css(self):
        # ↔（移動）と「進め」の隣に置き、hover で出す（タッチ端末は常時表示）。
        self.assertIn(".sessionadvance { right:44px; }", SOURCE)
        self.assertIn(".sessionmerge { right:92px; }", SOURCE)
        self.assertIn(".sessionrow:hover .sessionmerge", SOURCE)
        self.assertIn(".sessionrow .sessionmerge { opacity:1; }", SOURCE)
        self.assertIn(".sessionmove, .sessionadvance, .sessionmerge { position:absolute;", SOURCE)


if __name__ == "__main__":
    unittest.main()
