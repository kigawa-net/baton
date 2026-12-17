import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- poll backoff (shared, testable) ---"
END = "// --- /poll backoff ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class PollSkipCountTest(unittest.TestCase):
    def test_progression(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("no fails", pollSkipCount(0), 1);
check("1 fail", pollSkipCount(1), 1);
check("2 fails", pollSkipCount(2), 1);
check("3 fails", pollSkipCount(3), 2);
check("4 fails", pollSkipCount(4), 4);
check("5 fails", pollSkipCount(5), 8);
check("6+ fails cap", pollSkipCount(6), 16);
check("20 fails cap", pollSkipCount(20), 16);
check("null", pollSkipCount(null), 1);
console.log("backoff OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("backoff OK", result.stdout)


class PollBackoffWiringTest(unittest.TestCase):
    def test_start_polling_uses_backoff(self):
        # 失敗が続くセッションの高速ポーリングを間引き、成功で戻す。
        self.assertIn("if (ticks % pollSkipCount(state.pollFails) !== 0) return;", SOURCE)
        self.assertIn("state.pollFails = 0;", SOURCE)
        self.assertIn("state.pollFails += 1;", SOURCE)

    def test_state_has_poll_fails(self):
        self.assertIn("pollFails: 0,", SOURCE)


if __name__ == "__main__":
    unittest.main()
