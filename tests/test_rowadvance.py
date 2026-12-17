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


@unittest.skipUnless(shutil.which("node"), "node is required")
class AdvancePayloadTest(unittest.TestCase):
    def test_payload(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        # advancePayloadFor のみを取り出す（isActiveNow はスタブに置き換える）。
        fn = block[block.index("function advancePayloadFor"):block.index("async function advanceSessionRow")]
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
console.log("rowadv OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rowadv OK", result.stdout)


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

    def test_delivery_and_labels(self):
        self.assertIn('advancePayloadFor(session, ($("delivery") || {}).value || "")', SOURCE)
        self.assertIn('"ui:row-advance": "行から「進めて」"', SOURCE)

    def test_css(self):
        # ↔（移動）の隣に置き、hover で出す（タッチ端末は常時表示）。
        self.assertIn(".sessionadvance { right:44px; }", SOURCE)
        self.assertIn(".sessionrow:hover .sessionadvance", SOURCE)
        self.assertIn(".sessionrow .sessionadvance { opacity:1; }", SOURCE)


if __name__ == "__main__":
    unittest.main()
