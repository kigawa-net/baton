import hashlib
import importlib.machinery
import importlib.util
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_appassets_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_appassets_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}
ORIG_HTML = mod.INDEX_HTML


class FakeHandler(mod.Handler):
    def __init__(self, headers=None, method="GET"):
        self.headers = dict(headers or {})
        self.command = method
        self.path = "/app.js"
        self.sent = []
        self.body = b""

    def send_response(self, status):
        self.sent.append(("status", status))

    def send_header(self, name, value):
        self.sent.append(("header", name, value))

    def end_headers(self):
        self.sent.append(("end",))

    @property
    def wfile(self):
        outer = self

        class W:
            def write(self, data):
                outer.body += data
        return W()

    @property
    def server(self):
        return SimpleNamespace(cors=set())


def headers_of(handler):
    return dict((e[1], e[2]) for e in handler.sent if e[0] == "header")


def status_of(handler):
    return [e[1] for e in handler.sent if e[0] == "status"][0]


class SplitIndexTest(unittest.TestCase):
    def tearDown(self):
        # INDEX_HTML を差し替えたテストのあとは元へ戻し、キャッシュも捨てる。
        mod.INDEX_HTML = ORIG_HTML
        mod._INDEX_SPLIT.update(src=None, ver=None, page="", css=None, js=None, jsv="", cssv="")
        mod._INDEX_TEXT.update(src=None, ver=None, text="")

    def test_page_loads_css_and_js_from_separate_urls(self):
        page = mod.index_page_html()
        self.assertNotIn("<style>", page)
        self.assertNotIn("__BATON_VERSION__", page)
        # 埋め込みの JS は無い（<script> は src 付きの1つだけ）。
        self.assertEqual(page.count("<script"), 1)
        self.assertNotIn("<script>\n", page)
        css_v = mod.app_asset_version("css")
        js_v = mod.app_asset_version("js")
        self.assertRegex(css_v, r"^[0-9a-f]{16}$")
        self.assertRegex(js_v, r"^[0-9a-f]{16}$")
        self.assertIn('<link rel="stylesheet" href="/app.css?v=' + css_v + '">', page)
        self.assertIn('<script src="/app.js?v=' + js_v + '"></script>', page)
        # 外枠は埋め込みの全体より十分小さい（CSS 約47KB・JS 約460KB を外した分）。
        self.assertLess(len(page.encode("utf-8")), len(mod.INDEX_HTML.encode("utf-8")) // 4)

    def test_parts_match_the_inline_page(self):
        js, css = mod.app_js(), mod.app_css()
        self.assertTrue(js.startswith("\nconst CLIENT_VERSION = "))
        self.assertIn('const CLIENT_VERSION = "' + mod.VERSION + '"', js)
        self.assertNotIn("__BATON_VERSION__", js)
        self.assertIn(":root {", css)
        # 外枠 + CSS + JS をつなぎ直すと、埋め込みの全体と完全に一致する（欠落なし）。
        rebuilt = (mod.index_page_html()
                   .replace('<link rel="stylesheet" href="/app.css?v=' + mod.app_asset_version("css") + '">',
                            "<style>" + css + "</style>")
                   .replace('<script src="/app.js?v=' + mod.app_asset_version("js") + '"></script>',
                            "<script>" + js + "</script>"))
        self.assertEqual(rebuilt, mod.index_html())

    def test_url_version_is_content_hash(self):
        # URL の ?v= は中身のハッシュ（版番号ではない）。中身が変われば変わる。
        js_v, css_v = mod.app_asset_version("js"), mod.app_asset_version("css")
        self.assertEqual(js_v, hashlib.sha256(mod.app_js().encode("utf-8")).hexdigest()[:16])
        self.assertEqual(css_v, hashlib.sha256(mod.app_css().encode("utf-8")).hexdigest()[:16])
        old_page = mod.index_page_html()
        end = ORIG_HTML.rindex("</script>")
        mod.INDEX_HTML = ORIG_HTML[:end] + "\n// 追記\n" + ORIG_HTML[end:]
        new_v = mod.app_asset_version("js")
        self.assertNotEqual(new_v, js_v)
        self.assertEqual(mod.app_asset_version("css"), css_v)  # CSS は変わらない
        self.assertIn("/app.js?v=" + new_v, mod.index_page_html())
        self.assertNotEqual(mod.index_page_html(), old_page)

    def test_falls_back_to_inline_when_structure_differs(self):
        # <script> が2つあるなど想定外の形のときは分けず、埋め込みのまま出す。
        broken = ORIG_HTML.replace("<script>\nconst CLIENT_VERSION", "<script>/*x*/</script>\n<script>\nconst CLIENT_VERSION", 1)
        self.assertNotEqual(broken, ORIG_HTML)
        mod.INDEX_HTML = broken
        self.assertEqual(mod.index_page_html(), mod.index_html())
        self.assertEqual(mod.index_html(), broken.replace("__BATON_VERSION__", mod.VERSION))
        self.assertIsNone(mod.app_js())
        self.assertIsNone(mod.app_css())
        self.assertIsNone(mod.app_pack("/app.js"))
        sw = mod.sw_js()
        self.assertNotIn("/app.js?v=", sw)
        self.assertNotIn("__APP_", sw)

    def test_service_worker_precaches_versioned_assets(self):
        js = mod.sw_js()
        self.assertNotIn("__BATON_VERSION__", js)
        self.assertNotIn("__APP_", js)
        self.assertIn('"/app.js?v=' + mod.app_asset_version("js") + '"', js)
        self.assertIn('"/app.css?v=' + mod.app_asset_version("css") + '"', js)
        # 版付きの URL は先にキャッシュを見る（中身が変わらないため）。
        self.assertIn('if (url.pathname === "/app.js" || url.pathname === "/app.css") {', js)
        self.assertIn("caches.match(event.request).then((hit) => hit || fetch(event.request)", js)


class AppAssetRouteTest(unittest.TestCase):
    def test_versioned_request_is_immutable(self):
        for path, ctype in (("/app.js", "application/javascript; charset=utf-8"),
                            ("/app.css", "text/css; charset=utf-8")):
            kind = "js" if path == "/app.js" else "css"
            h = FakeHandler({"Accept-Encoding": "gzip"})
            h.send_app_asset(path, {"v": [mod.app_asset_version(kind)]})
            headers = headers_of(h)
            self.assertEqual(status_of(h), 200)
            self.assertEqual(headers["Content-Type"], ctype)
            self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
            self.assertEqual(headers["Content-Encoding"], "gzip")
            self.assertTrue(headers["ETag"].startswith('W/"'))

    def test_unversioned_or_other_version_revalidates(self):
        for query in ({}, {"v": ["0000000000000000"]}):
            h = FakeHandler()
            h.send_app_asset("/app.js", query)
            headers = headers_of(h)
            self.assertEqual(status_of(h), 200)
            self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_if_none_match_returns_304(self):
        pack = mod.app_pack("/app.js")
        h = FakeHandler({"If-None-Match": pack["etag"]})
        h.send_app_asset("/app.js", {"v": [mod.app_asset_version("js")]})
        self.assertEqual(status_of(h), 304)
        self.assertEqual(h.body, b"")

    def test_route_is_public_and_before_auth(self):
        # ページの <link> / <script src> では認証ヘッダーを付けられないため、
        # vendor と同じく認証チェックの前に置く（manifest / sw.js と同じ並び）。
        public_part = SOURCE[SOURCE.index("def do_GET"):SOURCE.index("if not self.authorized")]
        self.assertIn('if path in ("/app.js", "/app.css"):', public_part)
        self.assertIn("self.send_app_asset(path, query)", public_part)


if __name__ == "__main__":
    unittest.main()
