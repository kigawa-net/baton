import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- session sort (shared, testable) ---"
END = "// --- /session sort ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class SortReverseTest(unittest.TestCase):
    def test_reverse(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const sessions = [{id: "read"}, {id: "active"}, {id: "pending"}, {id: "unread"}];
const flags = {read: {}, unread: {unread: true}, active: {active: true}, pending: {pending: true, unread: true, active: true}};
const flagFn = (s) => flags[s.id];
check("normal", sortSessionsVisible(sessions, flagFn).map((s) => s.id), ["pending", "unread", "read", "active"]);
check("reverse", sortSessionsVisible(sessions, flagFn, true).map((s) => s.id), ["active", "read", "unread", "pending"]);
// 元の配列は壊さない（コピーに並べ替える）。
check("no-mutate", sessions.map((s) => s.id), ["read", "active", "pending", "unread"]);
console.log("sortreverse OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sortreverse OK", result.stdout)


class SortReverseWiringTest(unittest.TestCase):
    def test_wiring(self):
        # チェックボックスと保存・復元があること。
        self.assertIn('id="reverse"', SOURCE)
        self.assertIn("function isReverseSort", SOURCE)
        self.assertIn("function setReverseSort", SOURCE)
        self.assertIn('"baton-reverse"', SOURCE)
        self.assertIn("sortSessionsVisible(group.sessions, flagsOf, reverse)", SOURCE)
        # 逆順のときは「最新」（新しい順）を出さない。逆順と矛盾するため。
        self.assertIn("!flat && !searching && !reverse && groups.length >= 2", SOURCE)
        self.assertIn('await safe(async () => { $("reverse").checked = isReverseSort(); });', SOURCE)
        # 再描画スキップの署名に含めて、チェックの変え替えで必ず描き直す。
        self.assertIn("hideRunning ? \"1\" : \"0\", reverse ? \"1\" : \"0\"", SOURCE)
        # 計測ラベル。
        self.assertIn('"ui:reverse-sort": "逆順切替"', SOURCE)

    def test_measured(self):
        idx = SOURCE.index('$("reverse").addEventListener("change"')
        block = SOURCE[idx:idx + 260]
        self.assertIn("setReverseSort($(\"reverse\").checked);", block)
        self.assertIn('usageRecord(localStorage, "ui:reverse-sort");', block)
        self.assertIn('usageRecordServer("ui:reverse-sort");', block)


if __name__ == "__main__":
    unittest.main()
