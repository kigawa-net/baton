import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
API_START = "// --- api timeout (shared, testable) ---"
API_END = "// --- /api timeout ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class ApiTimeoutTest(unittest.TestCase):
    def test_is_timeout_error(self):
        block = SOURCE[SOURCE.index(API_START) + len(API_START):SOURCE.index(API_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
function AbortLike(name) { this.name = name; }
check("const", API_TIMEOUT_MS, 120000);
check("abort", isTimeoutError(new AbortLike("AbortError")), true);
check("message", isTimeoutError(new Error("abort: timeout")), true);
check("normal", isTimeoutError(new Error("boom")), false);
check("empty", isTimeoutError(null), false);
console.log("api-timeout OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("api-timeout OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
