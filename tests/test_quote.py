import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- reply quote (shared, testable) ---"
END = "// --- /reply quote ---"


def block():
    return SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]


class QuoteWiringTest(unittest.TestCase):
    def test_quote_button(self):
        # 各発言に「引用」ボタンがあり、送信欄へ差し込む。
        self.assertIn('quote.textContent = "引用";', SOURCE)
        self.assertIn("insertQuote(message.text);", SOURCE)
        self.assertIn("function quoteForReply(text, maxLines, maxChars)", SOURCE)
        # 引用は qgroup（質問のまとまり）には出さない。
        self.assertIn("if (message.text && !qgroup) {", SOURCE)
        self.assertIn('"ui:quote": "引用"', SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class QuoteRuntimeTest(unittest.TestCase):
    def test_quote_for_reply(self):
        script = block() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("empty", quoteForReply(""), "");
check("blank", quoteForReply("   \n\n"), "");
check("one", quoteForReply("hello"), "> hello\n> \n");
check("three", quoteForReply("a\nb\nc\nd"), "> a\n> b\n> c\n> \n");
check("skip-leading-blank", quoteForReply("\n\nfirst"), "> first\n> \n");
check("crlf", quoteForReply("a\r\nb"), "> a\n> b\n> \n");
const long = quoteForReply("x".repeat(400), 3, 100);
check("limit", long.length, 100 + 1 + 2 + 4);  // "> " + 100 + "…" + "\n> \n"
check("ellipsis", long.indexOf("…") > 0, true);
check("null", quoteForReply(null), "");
console.log("quote OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("quote OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
