import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- markdown renderer ---"
END = "// --- /markdown renderer ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class MarkdownTest(unittest.TestCase):
    def test_renderer(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  if (!actual.includes(expected)) {
    console.error(name + " failed: " + actual);
    process.exit(1);
  }
}
check("bold", renderMarkdown("**x**"), "<strong>x</strong>");
check("escape", renderMarkdown("`<script>`"), "&lt;script&gt;");
if (renderMarkdown("<img src=x onerror=1>").includes("<img")) {
  console.error("raw HTML must be escaped");
  process.exit(1);
}
check("code", renderMarkdown("```js\nconst x = 1 < 2;\n```"), '<pre><code class="language-js">');
// コードブロック中の URL もクリックできる（コピー・選択の文字列は変わらない）。
check("fence-autolink", renderMarkdown("```bash\ncurl https://example.com/a -H 'X: 1'\n```"),
  '<a href="https://example.com/a" target="_blank" rel="noopener noreferrer">https://example.com/a</a>');
check("fence-plain", renderMarkdown("```js\nconst x = 1 < 2;\n```"), "const x = 1 &lt; 2;");
check("fence-escape", renderMarkdown("```html\n<script>x</script>\n```"), "&lt;script&gt;x&lt;/script&gt;");
check("fence-wildcard", renderMarkdown("```\nhttps://exkes-*.example.com/x\n```"),
  "https://exkes-*.example.com/x</code>");
check("fence-escape-only", linkifyCodeBlock("a < b & c"), "a &lt; b &amp; c");
check("link", renderMarkdown("[a](https://e/x_y)"), 'href="https://e/x_y"');
check("link-title", renderMarkdown('[a](https://e/x_y "ttl")'), '>a</a>');
check("autolink", renderMarkdown("see https://example.com/x_y here"), 'href="https://example.com/x_y"');
check("autolink-target", renderMarkdown("https://example.com/"), 'target="_blank"');
check("autolink-trail", renderMarkdown("go https://example.com/a."), ">https://example.com/a</a>.");
check("autolink-jp", renderMarkdown("「https://example.com/」"), ">https://example.com/</a>");
check("autolink-code", renderMarkdown("`https://example.com/`"), '><code>https://example.com/</code></a>');
check("autolink-jp-tight", renderMarkdown("詳細はhttps://example.com/aです"), '>https://example.com/a</a>');
check("autolink-jp-fullwidth", renderMarkdown("https://example.com/a。"), '>https://example.com/a</a>。');
check("code-plain", renderMarkdown("`npm i`"), "<code>npm i</code>");
// URL の直後にインラインコードが続いても、プレースホルダをまたいでリンクが壊れないこと。
check("autolink-adj-code", renderMarkdown("https://a.example/x`https://b.example/y`"), '>https://a.example/x</a><a href="https://b.example/y"');
check("link-label-code", renderMarkdown("[`https://a.example/x`](https://b.example/y)"), '<a href="https://b.example/y"');
check("link-href-code", renderMarkdown("[a](`code`)"), "[a](");
check("autolink-quoted", renderMarkdown('参照 "https://example.com/a" です'),
  '&quot;<a href="https://example.com/a"');
check("autolink-eq", renderMarkdown("apiBase=https://example.com/a"),
  'href="https://example.com/a"');
check("autolink-fullwidth-paren", renderMarkdown("（https://example.com/a）"),
  ">https://example.com/a</a>）");
check("autolink-code-bare", renderMarkdown("`https://`"), "<code>https://</code>");
check("autolink-html-escaped", renderMarkdown('<a href="https://example.com/">x</a>'),
  "&lt;a href=");
check("autolink-bold", renderMarkdown("**https://example.com/a**"),
  '<strong><a href="https://example.com/a"');
check("autolink-wildcard", renderMarkdown("`https://exkes-*.example.com/x`"),
  "<code>https://exkes-*.example.com/x</code>");
check("heading", renderMarkdown("# t"), "<h1>t</h1>");
check("list", renderMarkdown("- a\n- b"), "<ul>");
check("table", renderMarkdown("| a | b |\n| --- | --- |\n| 1 | 2 |"), "<table>");
check("quote", renderMarkdown("> q"), "<blockquote>");
check("hr", renderMarkdown("---"), "<hr>");
console.log("markdown OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("markdown OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
