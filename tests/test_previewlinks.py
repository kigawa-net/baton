import importlib.machinery
import importlib.util
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
loader = importlib.machinery.SourceFileLoader("baton_previewlinks", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_previewlinks", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class InjectPreviewLinksTest(unittest.TestCase):
    def test_body(self):
        raw = b"<html><body><a href='a.html'>x</a></body></html>"
        out = baton.inject_preview_links(raw)
        self.assertIn(b"batonPath", out)
        self.assertLess(out.index(b"batonPath"), out.index(b"</body>"))

    def test_no_body(self):
        raw = b"<!doctype html><p>hi</p>"
        out = baton.inject_preview_links(raw)
        self.assertTrue(out.startswith(raw))
        self.assertIn(b"batonPath", out)

    def test_non_html(self):
        self.assertEqual(baton.inject_preview_links(b"\x00\x01"), b"\x00\x01")
        self.assertEqual(baton.inject_preview_links(b"plain text"), b"plain text")

    def test_script_skips_frames(self):
        # 別タブ（トップレベル）で開いたときは通常のリンクとして動かす。
        self.assertIn(b"window===window.top", baton.PREVIEW_LINK_SCRIPT.encode("utf-8"))


class MarkdownPreviewWiringTest(unittest.TestCase):
    def test_frontend(self):
        for needle in ("function showMarkdownPreview(rel, text)",
                       "function filePreviewBase(rel)",
                       "isMarkdownFile(data.path)",
                       "MD_PREVIEW_MAX",
                       'window.addEventListener("message"',
                       "data.batonPath",
                       "function decorateFilePaths(container, baseDir)",
                       "async function openChatPath(path, opts)"):
            self.assertIn(needle, SOURCE)

    def test_preview_route_injects(self):
        self.assertIn('(query.get("inject") or [""])[0] == "1"', SOURCE)

    def test_style(self):
        self.assertIn(".md a.mdlink", SOURCE)
        self.assertIn("#filepreview .filemd", SOURCE)

    def test_toggle_handles_md(self):
        self.assertIn('fileUI.preview === "md"', SOURCE)

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_render_inline_relative_link(self):
        start = "function renderInline(source) {"
        end = "\nfunction splitTableRow(line) {"
        block = SOURCE[SOURCE.index(start):SOURCE.index(end)]
        script = ("function escapeHtml(text) { return String(text).replace(/&/g, '&amp;')"
                  ".replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\"/g, '&quot;')"
                  ".replace(/'/g, '&#39;'); }\n") + block + r'''
const html = renderInline("[doc](sub/a.md) と [web](https://example.com/x)");
if (html.indexOf('data-mdpath="sub/a.md"') < 0) { console.error(html); process.exit(1); }
if (html.indexOf('href="https://example.com/x"') < 0) { console.error(html); process.exit(1); }
if (renderInline("[m](mailto:a@b)").indexOf("mailto:") >= 0) { console.error("mailto leaked"); process.exit(1); }
if (renderInline("[toc](#概要)").indexOf("href") >= 0) { console.error("anchor became a link"); process.exit(1); }
console.log("inline OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("inline OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
