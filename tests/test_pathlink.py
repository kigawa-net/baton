import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- chat paths (shared, testable) ---"
END = "// --- /chat paths ---"
loader = importlib.machinery.SourceFileLoader("baton_locate", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_locate", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class ChatPathWiringTest(unittest.TestCase):
    def test_render_calls_decoration(self):
        # 会話本文と質問本文の両方で、パスのクリック化を通す。
        self.assertGreaterEqual(SOURCE.count("decorateFilePaths("), 3)
        self.assertIn("decorateCodeBlocks(body);\n      decorateFilePaths(body);", SOURCE)
        self.assertIn("decorateCodeBlocks(qb);\n          decorateFilePaths(qb);", SOURCE)

    def test_open_path_handler(self):
        for needle in ("function openChatPath(path, opts)",
                       "function locateChatPath(path, dir)",
                       "function appendPathChoices(query, matches, chosen)",
                       "function openLocatedMatch(match)",
                       "function decorateFilePaths(container, baseDir)",
                       'usageRecordServer("ui:path-open")',
                       'id="files"'):
            self.assertIn(needle, SOURCE)

    def test_locate_route(self):
        self.assertIn('"/locate": _get_locate,', SOURCE)
        self.assertIn("def locate_path(session_dir, rel, workspace", SOURCE)
        self.assertIn("def _locate_search(", SOURCE)

    def test_style(self):
        self.assertIn(".md .filepath", SOURCE)
        self.assertIn("cursor:pointer", SOURCE)


class LocatePathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        # 実環境のホーム（他の作業ディレクトリ）を検索しないよう、テスト内の
        # ホームに差し替える。HOME 基準の展開は os.path.expanduser が読む。
        self._old_home = os.environ.get("HOME")
        self.home = self.root / "home"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        self.repo_a = self.root / "org" / "repo-a"
        self.repo_b = self.root / "org" / "repo-b"
        (self.repo_a / "src").mkdir(parents=True)
        (self.repo_a / ".github" / "workflows").mkdir(parents=True)
        (self.repo_b / "docs").mkdir(parents=True)
        (self.repo_a / "src" / "a.ts").write_text("a", encoding="utf-8")
        (self.repo_a / ".github" / "workflows" / "release.yml").write_text("r", encoding="utf-8")
        (self.repo_b / "README.md").write_text("b", encoding="utf-8")
        (self.repo_b / "docs" / "guide.md").write_text("g", encoding="utf-8")

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self.tmp.cleanup()

    def locate(self, rel, session=None):
        return baton.locate_path(str(session or self.repo_b), rel, str(self.root))

    def test_direct_relative(self):
        result = self.locate("README.md")
        self.assertFalse(result["searched"])
        self.assertEqual(result["matches"][0]["path"], str(self.repo_b / "README.md"))
        self.assertFalse(result["matches"][0]["dir"])

    def test_direct_directory(self):
        result = self.locate("docs")
        self.assertTrue(result["matches"][0]["dir"])
        self.assertEqual(result["matches"][0]["path"], str(self.repo_b / "docs"))

    def test_missing_session_dir(self):
        # dir 省略（セッションにディレクトリが無い等）でも例外を出さず、
        # ワークスペースから探す。None を Path に渡すと TypeError で 500 になる。
        for session in ("", None):
            result = baton.locate_path(session, "README.md", str(self.root))
            self.assertTrue(result["searched"], session)
            self.assertTrue(result["matches"], session)
            self.assertEqual(result["matches"][0]["path"],
                             str(self.repo_b / "README.md"), session)

    def test_missing_session_dir_not_found(self):
        result = baton.locate_path("", "no-such-file-xyz.md", str(self.root))
        self.assertEqual(result["matches"], [])

    def test_absolute_inside(self):
        result = self.locate(str(self.repo_a / "src" / "a.ts"))
        self.assertEqual(result["matches"][0]["path"], str(self.repo_a / "src" / "a.ts"))

    def test_absolute_outside_rejected(self):
        result = self.locate("/etc/passwd")
        self.assertEqual(result["matches"], [])

    def test_absolute_wrong_hierarchy_falls_back_to_tail(self):
        # AI が階層を間違えた絶対パスは、末尾 2 階層 → ファイル名で救済する。
        result = self.locate("/home/nobody/organization/repo-a/src/a.ts")
        self.assertEqual(result["matches"][0]["path"], str(self.repo_a / "src" / "a.ts"))
        single = self.locate("/home/nobody/work/a.ts")
        self.assertEqual(single["matches"][0]["path"], str(self.repo_a / "src" / "a.ts"))

    def test_suffix_search(self):
        # セッションのディレクトリには無いが、ワークスペース内の別リポジトリにある。
        result = self.locate("src/a.ts")
        self.assertTrue(result["searched"])
        self.assertEqual(result["matches"][0]["path"], str(self.repo_a / "src" / "a.ts"))

    def test_nested_suffix_search(self):
        result = self.locate(".github/workflows/release.yml")
        self.assertEqual(result["matches"][0]["path"],
                         str(self.repo_a / ".github" / "workflows" / "release.yml"))

    def test_basename_search_multiple(self):
        result = self.locate("guide.md")
        self.assertEqual(result["matches"][0]["path"], str(self.repo_b / "docs" / "guide.md"))

    def test_missing(self):
        result = self.locate("nope/never.ts")
        self.assertEqual(result["matches"], [])
        self.assertTrue(result["searched"])

    def test_home_relative(self):
        # ~/... はサーバー側でホームに展開して探す。
        result = self.locate("~/.config/opencode/NOTES.md")
        self.assertIn("matches", result)

    def test_no_escape(self):
        result = self.locate("../repo-a/src/a.ts")
        # セッションの外だがワークスペース内なので解決してよい。
        self.assertEqual(result["matches"][0]["path"], str(self.repo_a / "src" / "a.ts"))
        outside = self.locate(str(self.repo_b / ".." / ".." / ".." / "etc" / "passwd"))
        self.assertEqual(outside["matches"], [])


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
check("home", chatPathToken("~/x.ts"), "~/x.ts");
check("space", chatPathToken("a b/c.ts"), null);
check("nonsense", chatPathToken("foo:bar/baz.ts"), null);
check("git-internal", chatPathToken("/home/a/.git"), null);
check("git-head", chatPathToken(".git/HEAD"), null);
check("node-modules", chatPathToken("node_modules/x/index.js"), null);
check("model-name", chatPathToken("gpt-5.4"), null);
check("model-name-plain", chatPathToken("gpt-5.4", true), null);
check("home-rel", chatPathToken("~/.config/opencode/NOTES.md"), "~/.config/opencode/NOTES.md");
check("dotfile", chatPathToken(".gitignore"), ".gitignore");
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
check("prop-hidden", chatPathToken("document.hidden", true), null);
check("prop-ready", chatPathToken("readyState.open", true), null);
check("ctrl-dir", chatPathToken("Ctrl/", true), null);
check("real-dir", chatPathToken("merge/dirty/", true), "merge/dirty/");
check("real-dir2", chatPathToken("src/app/", true), "src/app/");
check("keep-code-icon", chatPathToken("icon.png", true), "icon.png");
check("keep-code-web", chatPathToken("index.html", true), "index.html");
console.log("chatpath OK");
''')

    def test_abs(self):
        self.run_block(r'''
check("rel", chatPathAbs("src/a.ts", "/home/u/proj"), "/home/u/proj/src/a.ts");
check("slash", chatPathAbs("./src/a.ts", "/home/u/proj/"), "/home/u/proj/src/a.ts");
check("abs", chatPathAbs("/abs/x", "/home/u"), "/abs/x");
check("home", chatPathAbs("~/x.md", "/home/u"), "~/x.md");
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
