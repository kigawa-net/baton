import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- running filter (shared, testable) ---"
END = "// --- /running filter ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class HideRunningFilterTest(unittest.TestCase):
    def test_filter(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const isActive = (s) => !!s.active;
check("hide", filterHideRunning([{id: "a", active: true}, {id: "b", active: false}], isActive).map((s) => s.id), ["b"]);
check("hide-keep-current", filterHideRunning([{id: "cur", active: true}, {id: "b", active: false}], isActive, "cur").map((s) => s.id), ["cur", "b"]);
check("hide-empty", filterHideRunning([], isActive), []);
check("hide-all", filterHideRunning([{id: "a", active: true}], isActive), []);
console.log("hiderunning OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("hiderunning OK", result.stdout)


class HideRunningWiringTest(unittest.TestCase):
    def test_wiring(self):
        # チェックボックスと保存・復元・適用があること。
        self.assertIn('id="hide-running"', SOURCE)
        self.assertIn("function isHideRunning", SOURCE)
        self.assertIn("function setHideRunning", SOURCE)
        self.assertIn('"baton-hide-running"', SOURCE)
        self.assertIn("filterHideRunning(visible, isActiveNow, currentId)", SOURCE)
        # 空になったときの案内と「条件をクリア」の対象。
        self.assertIn('if (hideRunning) return "hide-running";', SOURCE)
        self.assertIn("実行中以外のセッションはありません", SOURCE)
        self.assertIn("hasListFilter(searching, runningOnly, unreadOnly, hideRunning)", SOURCE)
        # 実行中のみ/実行中除くは同時に立たない（片方を選んだらもう片方を外す）。
        self.assertIn('if ($("running").checked && $("hide-running").checked)', SOURCE)
        self.assertIn('if ($("hide-running").checked && $("running").checked)', SOURCE)
        # 計測ラベル。
        self.assertIn('"ui:hide-running": "実行中除くフィルタ"', SOURCE)

    def test_measured(self):
        idx = SOURCE.index('$("hide-running").addEventListener("change"')
        block = SOURCE[idx:idx + 260]
        self.assertIn("setHideRunning($(\"hide-running\").checked);", block)
        self.assertIn('usageRecord(localStorage, "ui:hide-running");', block)
        self.assertIn('usageRecordServer("ui:hide-running");', block)


if __name__ == "__main__":
    unittest.main()
