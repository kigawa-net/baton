import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- terminal links (shared, testable) ---"
END = "// --- /terminal links ---"
LINKABLE_START = "function linkableUrl(url) {"
LINKABLE_END = "\nfunction bareUrlPlaceholders"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TerminalLinksTest(unittest.TestCase):
    def run_js(self, body):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        linkable = SOURCE[SOURCE.index(LINKABLE_START):SOURCE.index(LINKABLE_END)]
        script = linkable + block + body
        return subprocess.run(["node", "-e", script], capture_output=True, text=True)

    def check(self, body, expect="OK"):
        result = self.run_js(body)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn(expect, result.stdout)

    def test_find_url(self):
        self.check(r'''
const found = terminalLinksIn("see https://example.com/a here");
if (found.length !== 1) { console.error(found); process.exit(1); }
if (found[0].text !== "https://example.com/a") { console.error(found); process.exit(1); }
if (found[0].start !== 4 || found[0].end !== 25) { console.error(found); process.exit(1); }
console.log("OK");
''')

    def test_trailing_punctuation(self):
        self.check(r'''
const found = terminalLinksIn("go https://example.com/a. 次");
if (found.length !== 1 || found[0].text !== "https://example.com/a") { console.error(found); process.exit(1); }
if (found[0].start !== 3 || found[0].end !== 24) { console.error(found); process.exit(1); }
console.log("OK");
''')

    def test_japanese_stops_url(self):
        self.check(r'''
const found = terminalLinksIn("詳細はhttps://example.com/aです");
if (found.length !== 1 || found[0].text !== "https://example.com/a") { console.error(found); process.exit(1); }
console.log("OK");
''')

    def test_invalid_hosts_skipped(self):
        self.check(r'''
const found = terminalLinksIn("https:// と https://exkes-*.example.com/x と http://$PORT");
if (found.length !== 0) { console.error(found); process.exit(1); }
console.log("OK");
''')

    def test_word_prefix_not_linked(self):
        self.check(r'''
const found = terminalLinksIn("abchttp://example.com/a");
if (found.length !== 0) { console.error(found); process.exit(1); }
const eq = terminalLinksIn("apiBase=https://example.com/a");
if (eq.length !== 1 || eq[0].start !== 8) { console.error(eq); process.exit(1); }
console.log("OK");
''')

    def test_multiple_urls(self):
        self.check(r'''
const found = terminalLinksIn("a https://one.example/x b https://two.example/y");
if (found.length !== 2) { console.error(found); process.exit(1); }
if (found[0].text !== "https://one.example/x" || found[1].text !== "https://two.example/y") {
  console.error(found); process.exit(1);
}
console.log("OK");
''')

    def test_column_wide_chars(self):
        # 全角文字は 2 セル分。文字インデックスをセル列へ合わせる。
        self.check(r'''
function fakeLine(text, wide) {
  const cells = [];
  for (const ch of text) {
    cells.push(ch);
    if (wide && wide.indexOf(ch) >= 0) cells.push("");
  }
  return {
    getCell: (i) => (i >= 0 && i < cells.length ? {getChars: () => cells[i]} : undefined),
    translateToString: () => cells.join(""),
  };
}
const wide = fakeLine("日本語 https://example.com/a", "日本語");
const plain = fakeLine("abc https://example.com/a");
if (terminalColumnOf(plain, 4) !== 5) { console.error(terminalColumnOf(plain, 4)); process.exit(1); }
if (terminalColumnOf(wide, 4) !== 8) { console.error(terminalColumnOf(wide, 4)); process.exit(1); }
if (terminalColumnOf(plain, 0) !== 1) { console.error("start"); process.exit(1); }
console.log("OK");
''')

    def test_register_provider(self):
        self.check(r'''
const opened = [];
global.window = {open: (url) => opened.push(url)};
function fakeLine(text) {
  const cells = [...text];
  return {
    getCell: (i) => (i >= 0 && i < cells.length ? {getChars: () => cells[i]} : undefined),
    translateToString: () => cells.join(""),
  };
}
const providers = [];
const term = {
  buffer: {active: {getLine: (i) => (i === 0 ? fakeLine("curl https://example.com/a -s") : undefined)}},
  registerLinkProvider: (p) => providers.push(p),
};
if (registerTermLinks(term) !== true) { console.error("register failed"); process.exit(1); }
if (providers.length !== 1) { console.error("no provider"); process.exit(1); }
providers[0].provideLinks(1, (links) => {
  if (!links || links.length !== 1) { console.error(links); process.exit(1); }
  const link = links[0];
  if (link.text !== "https://example.com/a") { console.error(link); process.exit(1); }
  if (link.range.start.x !== 6 || link.range.start.y !== 1 || link.range.end.x !== 26 || link.range.end.y !== 1) {
    console.error(link.range); process.exit(1);
  }
  link.activate();
  if (opened[0] !== "https://example.com/a") { console.error(opened); process.exit(1); }
});
//該当行が無いときは undefined を返す
providers[0].provideLinks(9, (links) => {
  if (links !== undefined) { console.error(links); process.exit(1); }
});
console.log("OK");
''')

    def test_register_without_api(self):
        self.check(r'''
if (registerTermLinks(null) !== false) { console.error("null"); process.exit(1); }
if (registerTermLinks({}) !== false) { console.error("no api"); process.exit(1); }
console.log("OK");
''')


if __name__ == "__main__":
    unittest.main()
