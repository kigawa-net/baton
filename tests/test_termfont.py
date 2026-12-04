import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- terminal font (shared, testable) ---"
END = "// --- /terminal font ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TermFontTest(unittest.TestCase):
    def test_font_size(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) {
    console.error(name + " failed: got " + JSON.stringify(actual));
    process.exit(1);
  }
}
check("narrow", termFontSize(true), 12);
check("wide", termFontSize(false), 14);
check("undefined", termFontSize(), 14);
console.log("termfont OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("termfont OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
