import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- running filter (shared, testable) ---"
END = "// --- /running filter ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class RunningFilterTest(unittest.TestCase):
    def test_running_filter(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    console.error(name + " failed: got " + a + " want " + e);
    process.exit(1);
  }
}
const isActive = (s) => !!s.active;
check("count-none", countActive([], isActive), 0);
check("count-mixed", countActive([{active: true}, {active: false}, {active: true}], isActive), 2);
check("filter", filterRunning([{id: "a", active: true}, {id: "b", active: false}], isActive).map((s) => s.id), ["a"]);
check("filter-empty", filterRunning([], isActive), []);
check("elapsed-sec", fmtElapsed(5000), "5秒");
check("elapsed-zero", fmtElapsed(0), "0秒");
check("elapsed-min", fmtElapsed(125000), "2分");
check("elapsed-hour", fmtElapsed(3700000), "1時間1分");
check("elapsed-hour-exact", fmtElapsed(7200000), "2時間");
console.log("runningfilter OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("runningfilter OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
