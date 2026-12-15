import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "const CODE_COLLAPSE_LINES = 30;"
END = "function decorateCodeBlocks(container) {"


class CodeCollapseWiringTest(unittest.TestCase):
    def test_long_code_is_folded(self):
        self.assertIn(".md pre.collapsed { max-height:22em; overflow:hidden; }", SOURCE)
        self.assertIn(".md .codemore {", SOURCE)
        idx = SOURCE.index("function decorateCodeBlocks(container)")
        block = SOURCE[idx:idx + 2000]
        self.assertIn("if (shouldCollapseCode(code.textContent)) {", block)
        self.assertIn('more.className = "codemore";', block)
        self.assertIn("pre.classList.toggle(\"collapsed\")", block)
        # 折りたたみ中でもコピー・実行ボタンは使える（pre の子のまま）。
        self.assertIn('btn.className = "copybtn";', block)


@unittest.skipUnless(shutil.which("node"), "node is required")
class CodeCollapseRuntimeTest(unittest.TestCase):
    def test_helpers(self):
        script = SOURCE[SOURCE.index(START):SOURCE.index(END)] + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("empty", codeLineCount(""), 0);
check("one", codeLineCount("a"), 1);
check("trailing-newline", codeLineCount("a\n"), 1);
check("two", codeLineCount("a\nb\n"), 2);
check("blank-lines", codeLineCount("a\n\nb"), 3);
check("null", codeLineCount(null), 0);
check("short", shouldCollapseCode("a\nb"), false);
check("exact-limit", shouldCollapseCode(Array(30).fill("x").join("\n")), false);
check("over-limit", shouldCollapseCode(Array(31).fill("x").join("\n")), true);
check("custom-limit", shouldCollapseCode("a\nb\nc", 2), true);
console.log("codecollapse OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("codecollapse OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
