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
// 端末内に保存したサイズ（10〜20）があれば優先する。
check("stored-wide", termFontSize(false, 18), 18);
check("stored-narrow", termFontSize(true, 16), 16);
check("too-small", termFontSize(false, 8), 14);
check("too-big", termFontSize(false, 24), 14);
console.log("termfont OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("termfont OK", result.stdout)

    def test_font_controls(self):
        # ターミナルの文字サイズを端末内に記憶できる（10〜20px に制限）。
        self.assertIn('id="term-font-down"', SOURCE)
        self.assertIn('id="term-font-up"', SOURCE)
        self.assertIn("const TERM_FONT_MIN = 10;", SOURCE)
        self.assertIn("const TERM_FONT_MAX = 20;", SOURCE)
        self.assertIn("$(\"term-font-down\").onclick = () => shiftTermFont(-1);", SOURCE)
        self.assertIn("$(\"term-font-up\").onclick = () => shiftTermFont(1);", SOURCE)
        self.assertIn('"ui:term-font": "ターミナル文字サイズ"', SOURCE)


if __name__ == "__main__":
    unittest.main()
