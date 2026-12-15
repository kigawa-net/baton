import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def block():
    start = "// 検索語の一致位置を求める"
    end = "function sessionAriaLabel("
    return SOURCE[SOURCE.index(start):SOURCE.index(end)]


class HighlightWiringTest(unittest.TestCase):
    def test_rows_highlight_query(self):
        # 一覧の検索語は、タイトルとディレクトリの一致部分を強調する。
        self.assertIn(".session mark.hit { background:var(--accent); color:var(--bg);", SOURCE)
        self.assertIn("function fillHighlight(el, text, query)", SOURCE)
        idx = SOURCE.index("const title = document.createElement(\"div\");")
        block_ = SOURCE[idx:idx + 700]
        self.assertIn("fillHighlight(title,", block_)
        self.assertIn('$("search").value', block_)
        idx = SOURCE.index("const dirText = document.createElement(\"span\");")
        self.assertIn("fillHighlight(dirText, shortDir(session.directory)", SOURCE[idx:idx + 300])


@unittest.skipUnless(shutil.which("node"), "node is required")
class HighlightRuntimeTest(unittest.TestCase):
    def test_pure_helpers(self):
        script = block() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("none", highlightRanges("hello", ""), []);
check("basic", highlightRanges("hello", "ll"), [[2, 4]]);
check("case", highlightRanges("Hello World", "hello"), [[0, 5]]);
check("ja", highlightRanges("認証エラー認証", "認証"), [[0, 2], [5, 7]]);
check("and", highlightSegments("abc def", "abc def"), [
  {text: "abc", hit: true}, {text: " ", hit: false}, {text: "def", hit: true}]);
check("overlap", highlightRanges("abcd", "abc bcd"), [[0, 4]]);
check("no-hit", highlightSegments("abc", "z"), [{text: "abc", hit: false}]);
check("tail", highlightSegments("xyz", "x"), [{text: "x", hit: true}, {text: "yz", hit: false}]);
console.log("highlight OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("highlight OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
