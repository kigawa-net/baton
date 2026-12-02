import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
ERR_START = "// --- request errors (shared, testable) ---"
ERR_END = "// --- /request errors ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class ErrBannerTest(unittest.TestCase):
    def test_threshold(self):
        block = SOURCE[SOURCE.index(ERR_START) + len(ERR_START):SOURCE.index(ERR_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
check("zero", errBannerVisible(0), false);
check("one", errBannerVisible(1), false);
check("two", errBannerVisible(2), true);
check("many", errBannerVisible(5), true);
check("undef", errBannerVisible(undefined), false);
console.log("errbanner OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("errbanner OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
