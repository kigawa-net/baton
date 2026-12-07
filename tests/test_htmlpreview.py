import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
loader = importlib.machinery.SourceFileLoader("baton_html", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_html", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

PATH_START = "// --- file path (shared, testable) ---"
PATH_END = "// --- /file path ---"


class PreviewRelTest(unittest.TestCase):
    def test_absolute(self):
        self.assertEqual(baton.preview_rel("/preview/home/a/index.html"), "/home/a/index.html")

    def test_percent_decoded(self):
        self.assertEqual(baton.preview_rel("/preview/home/a/%E6%97%A5.html"), "/home/a/日.html")

    def test_plain(self):
        self.assertEqual(baton.preview_rel("/a/b.html"), "/a/b.html")

    def test_empty(self):
        self.assertEqual(baton.preview_rel(""), "")


class PreviewRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.sub = Path(self.root, "site", "css")
        self.sub.mkdir(parents=True)
        Path(self.root, "site", "index.html").write_text(
            '<!doctype html><link rel="stylesheet" href="css/app.css">', encoding="utf-8")
        Path(self.root, "site", "css", "app.css").write_text("body{color:#123}", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _get(self, path):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=self.root, token="", require_email="", cors=set())
        handler.headers = {}
        handler.command = "GET"
        handler.path = path
        sent = []
        handler.send_file_bytes = lambda body, mime, name, total, **kw: sent.append(
            {"body": body, "mime": mime, "name": name, "total": total})
        handler.send_payload = lambda status, payload, *a, **kw: sent.append(
            {"status": status, "payload": payload})
        handler.send_response = lambda status: sent.append({"status": status})
        handler.send_header = lambda *a, **kw: None
        handler.end_headers = lambda: None
        handler.wfile = SimpleNamespace(write=lambda raw: None)
        handler.do_GET()
        return sent

    def test_serves_html_by_absolute_path(self):
        target = str(Path(self.root, "site", "index.html"))
        sent = self._get("/preview" + target)
        self.assertTrue(sent and "body" in sent[-1], sent)
        self.assertEqual(sent[-1]["mime"], "text/html")
        self.assertIn(b"css/app.css", sent[-1]["body"])

    def test_serves_relative_asset(self):
        target = str(Path(self.root, "site", "css", "app.css"))
        sent = self._get("/preview" + target)
        self.assertTrue(sent and "body" in sent[-1], sent)
        self.assertIn(b"#123", sent[-1]["body"])

    def test_rejects_outside_root(self):
        with self.assertRaises(baton.RelayError):
            baton.preview_rel("/preview/etc/passwd")
            baton.read_raw_file(self.root, baton.preview_rel("/preview/etc/passwd"))


@unittest.skipUnless(shutil.which("node"), "node is required")
class PreviewPathTest(unittest.TestCase):
    def test_helpers(self):
        block = SOURCE[SOURCE.index(PATH_START) + len(PATH_START):SOURCE.index(PATH_END)]
        script = ("function check(name, actual, expected) {\n"
                  "  const a = JSON.stringify(actual), e = JSON.stringify(expected);\n"
                  "  if (a !== e) { console.error(name + ' failed: got ' + a + ' want ' + e); process.exit(1); }\n"
                  "}\n") + block + r'''
check("abs-join", fileAbsPath("/home/a", "site/index.html"), "/home/a/site/index.html");
check("abs-trailing", fileAbsPath("/home/a/", "site"), "/home/a/site");
check("abs-root", fileAbsPath("/", "site"), "/site");
check("abs-already", fileAbsPath("/home/a", "/abs/x.html"), "/abs/x.html");
check("abs-none", fileAbsPath("", "x"), "/x");
check("url-basic", filePreviewUrl("/home/a", "site/index.html"), "/preview/home/a/site/index.html?inject=1");
check("url-token", filePreviewUrl("/home/a", "i.html", "t1"), "/preview/home/a/i.html?inject=1&token=t1");
check("html-yes", isHtmlFile("a/index.html"), true);
check("html-htm", isHtmlFile("a/index.htm"), true);
check("html-xhtml", isHtmlFile("a/i.xhtml"), true);
check("html-no", isHtmlFile("a/i.css"), false);
check("html-query", isHtmlFile("i.html?x=1"), false);
check("md-yes", isMarkdownFile("docs/a.md"), true);
check("md-no", isMarkdownFile("a.txt"), false);
console.log("previewpath OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("previewpath OK", result.stdout)


class PreviewWiringTest(unittest.TestCase):
    def test_ui(self):
        html = baton.index_html()
        for needle in ('id="file-preview-toggle"', "showHtmlPreview", "isHtmlFile",
                       "filePreviewUrl", "sandbox", "htmlframe"):
            self.assertIn(needle, html)

    def test_routes(self):
        self.assertIn('path.startswith("/preview/")', SOURCE)
        self.assertIn("def preview_rel(url_path)", SOURCE)
        self.assertIn("def read_raw_file(", SOURCE)

    def test_html_is_sandboxed_when_served(self):
        # 生成物 HTML を別タブで開いても Baton の API を叩けないようにする。
        self.assertIn('"Content-Security-Policy", "sandbox allow-scripts', SOURCE)


if __name__ == "__main__":
    unittest.main()
