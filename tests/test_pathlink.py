import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- chat paths (shared, testable) ---"
END = "// --- /chat paths ---"


class ChatPathWiringTest(unittest.TestCase):
    def test_render_calls_decoration(self):
        # 会話本文と質問本文の両方で、パスのクリック化を通す。
        self.assertGreaterEqual(SOURCE.count("decorateFilePaths("), 3)
        self.assertIn("decorateCodeBlocks(body);\n      decorateFilePaths(body);", SOURCE)
        self.assertIn("decorateCodeBlocks(qb);\n          decorateFilePaths(qb);", SOURCE)

    def test_open_path_handler(self):
        for needle in ("function openChatPath(path)",
                       "function decorateFilePaths(container)",
                       'usageRecordServer("ui:path-open")',
                       'id="files"'):
            self.assertIn(needle, SOURCE)

    def test_style(self):
        self.assertIn(".md .filepath", SOURCE)
        self.assertIn("cursor:pointer", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ChatPathHelperTest(unittest.TestCase):
    def run_block(self, body):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = ("function check(name, actual, expected) {\n"
                  "  const a = JSON.stringify(actual), e = JSON.stringify(expected);\n"
                  "  if (a !== e) { console.error(name + ' failed: got ' + a + ' want ' + e); process.exit(1); }\n"
                  "}\n") + block + "\n" + body
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("chatpath OK", result.stdout)

    def test_token(self):
        self.run_block(r'''
check("abs", chatPathToken("/home/kigawa/dev/a/b.ts"), "/home/kigawa/dev/a/b.ts");
check("rel", chatPathToken("src/a.ts"), "src/a.ts");
check("dotrel", chatPathToken("./src/a.ts"), "./src/a.ts");
check("line", chatPathToken("src/a.ts:12"), "src/a.ts");
check("linecol", chatPathToken("src/a.ts:12:3"), "src/a.ts");
check("line-bare", chatPathToken("baton:4714"), "baton");
check("clock", chatPathToken("10:30"), null);
check("fragment", chatPathToken("src/a.ts#L12"), null);
check("plain-file", chatPathToken("README.md"), "README.md");
check("dir", chatPathToken("docs/"), "docs/");
check("punct", chatPathToken("（src/b.py）"), "src/b.py");
check("japanese", chatPathToken("ソミック石川_PoC解析_動画解説.html"), "ソミック石川_PoC解析_動画解説.html");
check("japanese-strict", chatPathToken("ソミック石川_PoC解析_動画解説.html", true), "ソミック石川_PoC解析_動画解説.html");
check("url", chatPathToken("https://example.com/a"), null);
check("scheme", chatPathToken("mailto:a@b"), null);
check("version", chatPathToken("v0.10.154"), null);
check("number", chatPathToken("0.10.154"), null);
check("fraction", chatPathToken("1/2"), null);
check("hostport", chatPathToken("example.com:8080"), null);
check("bare-word", chatPathToken("baton"), null);
check("home", chatPathToken("~/x.ts"), null);
check("space", chatPathToken("a b/c.ts"), null);
check("nonsense", chatPathToken("foo:bar/baz.ts"), null);
check("plain-prose", chatPathToken("windows/unix", true), null);
check("plain-dir-word", chatPathToken("apps/desktop", true), null);
check("plain-dir-slash", chatPathToken("docs/", true), "docs/");
check("plain-file", chatPathToken("apps/desktop/Cargo.toml", true), "apps/desktop/Cargo.toml");
check("plain-hidden", chatPathToken(".github/workflows", true), ".github/workflows");
check("plain-domain", chatPathToken("velink.app", true), null);
check("plain-domain-ok", chatPathToken("velink.app", false), "velink.app");
check("code-prose", chatPathToken("windows/unix", true), null);
check("code-domain", chatPathToken("velink.app", true), null);
check("code-endpoint", chatPathToken("/healthz", true), null);
console.log("chatpath OK");
''')

    def test_abs(self):
        self.run_block(r'''
check("rel", chatPathAbs("src/a.ts", "/home/u/proj"), "/home/u/proj/src/a.ts");
check("slash", chatPathAbs("./src/a.ts", "/home/u/proj/"), "/home/u/proj/src/a.ts");
check("abs", chatPathAbs("/abs/x", "/home/u"), "/abs/x");
check("nodir", chatPathAbs("x", ""), "x");
check("empty", chatPathAbs("", "/home/u"), "");
console.log("chatpath OK");
''')

    def test_parts(self):
        self.run_block(r'''
function paths(text) { return chatPathParts(text).filter((p) => p.path).map((p) => p.path); }
function rebuilt(text) { return chatPathParts(text).map((p) => p.text).join(""); }
check("plain", paths("see src/a.ts:12 now"), ["src/a.ts"]);
check("text-kept", rebuilt("see src/a.ts:12 now"), "see src/a.ts:12 now");
check("abs-and-url", paths("https://example.com/a と /home/a/b.ts"), ["/home/a/b.ts"]);
check("paren", paths("（src/b.py）"), ["src/b.py"]);
check("japanese-adjacent", paths("詳細はsrc/a.tsを参照"), ["src/a.ts"]);
check("line-bare", paths("baton:4714 を参照"), ["baton"]);
check("plain-prose", paths("windows/unix と check/test と src/a.ts"), ["src/a.ts"]);
check("japanese-rebuilt", rebuilt("詳細はsrc/a.tsを参照"), "詳細はsrc/a.tsを参照");
check("version", paths("バージョン v0.10.154 です"), []);
check("url-only", paths("https://example.com/a"), []);
check("sentence-dot", paths("open src/a.ts."), ["src/a.ts"]);
check("sentence-dot-text", rebuilt("open src/a.ts."), "open src/a.ts.");
check("none", paths("ただの文章です"), []);
console.log("chatpath OK");
''')


if __name__ == "__main__":
    unittest.main()
