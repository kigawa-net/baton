import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- waking retry (shared, testable) ---"
END = "// --- /waking retry ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class WakingRetryTest(unittest.TestCase):
    def test_time_based(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const now = 1000000000000;
check("right after start", wakingRetryAllowed(now, now), true);
check("3 min in (real boot)", wakingRetryAllowed(now, now + 3 * 60 * 1000), true);
check("5 min in", wakingRetryAllowed(now, now + 5 * 60 * 1000), true);
check("10 min in", wakingRetryAllowed(now, now + 10 * 60 * 1000), false);
check("20 min in", wakingRetryAllowed(now, now + 20 * 60 * 1000), false);
console.log("wakingretry OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("wakingretry OK", result.stdout)


class WakingRetryWiringTest(unittest.TestCase):
    def test_api_loop_uses_deadline(self):
        # 回数上限（60回×2.5秒=150秒）だと起動2〜4分の pod で起動完了前に諦めてしまう。
        self.assertIn("wakingRetryAllowed(wakingStartedAt, Date.now())", SOURCE)
        self.assertIn("const wakingStartedAt = Date.now();", SOURCE)

    def test_deadline_is_10_minutes(self):
        self.assertIn("const WAKE_RETRY_MS = 10 * 60 * 1000;", SOURCE)


if __name__ == "__main__":
    unittest.main()
