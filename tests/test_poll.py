import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
POLL_START = "// --- polling (shared, testable) ---"
POLL_END = "// --- /polling ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class PollTest(unittest.TestCase):
    def test_expiry(self):
        block = SOURCE[SOURCE.index(POLL_START) + len(POLL_START):SOURCE.index(POLL_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
check("interval", POLL_INTERVAL_MS, 1500);
check("deadline", POLL_DEADLINE_MS, 3600000);
check("idle-every", IDLE_POLL_EVERY, 10);
check("running", shouldPollFetch(1, true), true);
check("idle-skip", shouldPollFetch(1, false), false);
check("idle-fetch", shouldPollFetch(10, false), true);
check("idle-0", shouldPollFetch(0, false), true);
check("fresh", pollExpired(1000, 2000), false);
check("boundary", pollExpired(0, 3600000), false);
check("expired", pollExpired(0, 3600001), true);
console.log("poll OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("poll OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
