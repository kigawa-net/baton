import gzip
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("baton_static_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_static_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}


class FakeHandler(mod.Handler):
    def __init__(self, headers=None, method="GET"):
        self.headers = dict(headers or {})
        self.command = method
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


class StaticPackTest(unittest.TestCase):
    def test_pack_is_reused_while_same_object(self):
        text = "x" * 4096
        first = mod.static_pack("test-same", text)
        second = mod.static_pack("test-same", text)
        self.assertIs(first, second)  # gzip をし直さない
        self.assertEqual(first["raw"], text.encode())
        self.assertEqual(len(first["gz"]), len(gzip.compress(text.encode(), 6)))

    def test_pack_is_built_again_when_text_changes(self):
        text = "x" * 4096
        first = mod.static_pack("test-change", text)
        second = mod.static_pack("test-change", text + "!")
        self.assertIsNot(first, second)
        self.assertNotEqual(first["etag"], second["etag"])

    def test_etag_depends_on_content(self):
        a = mod.static_pack("test-a", "x" * 4096)
        b = mod.static_pack("test-b", "x" * 4096)
        c = mod.static_pack("test-c", "y" * 4096)
        self.assertEqual(a["etag"], b["etag"])  # 中身が同じなら同じ
        self.assertNotEqual(a["etag"], c["etag"])

    def test_small_content_has_no_gzip(self):
        self.assertEqual(mod.static_pack("test-small", "short")["gz"], b"")


class StaticResponseTest(unittest.TestCase):
    def test_index_is_served_gzipped_with_etag(self):
        h = FakeHandler({"Accept-Encoding": "gzip"})
        h.send_static(mod.index_pack(), "text/html; charset=utf-8", "no-cache")
        headers = headers_of(h)
        self.assertEqual(status_of(h), 200)
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(headers["Cache-Control"], "no-cache")
        self.assertTrue(headers["ETag"].startswith('W/"'))
        self.assertEqual(headers["Vary"], "Accept-Encoding")
        self.assertEqual(int(headers["Content-Length"]), len(h.body))
        self.assertIn(b"<!doctype html>", gzip.decompress(h.body))

    def test_index_is_plain_without_accept_encoding(self):
        h = FakeHandler()
        h.send_static(mod.index_pack(), "text/html; charset=utf-8", "no-cache")
        headers = headers_of(h)
        self.assertNotIn("Content-Encoding", headers)
        self.assertEqual(int(headers["Content-Length"]), len(h.body))
        # 配信するページは CSS と JS を外した外枠（v0.10.570）。index_html() は
        # 埋め込んだままの全体で、素材（テストや分割の元）に使う。
        self.assertEqual(len(h.body), len(mod.index_page_html().encode("utf-8")))
        self.assertLess(len(h.body), len(mod.index_html().encode("utf-8")) // 4)

    def test_matching_if_none_match_returns_304(self):
        etag = mod.index_pack()["etag"]
        h = FakeHandler({"Accept-Encoding": "gzip", "If-None-Match": etag})
        h.send_static(mod.index_pack(), "text/html; charset=utf-8", "no-cache")
        headers = headers_of(h)
        self.assertEqual(status_of(h), 304)
        self.assertEqual(h.body, b"")
        self.assertNotIn("Content-Length", headers)
        self.assertEqual(headers["ETag"], etag)
        self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_stale_etag_returns_200(self):
        h = FakeHandler({"If-None-Match": 'W/"stale"'})
        h.send_static(mod.index_pack(), "text/html; charset=utf-8", "no-cache")
        self.assertEqual(status_of(h), 200)
        self.assertGreater(len(h.body), 0)

    def test_etag_match_ignores_weak_prefix_and_quotes(self):
        etag = mod.index_pack()["etag"]
        for supplied in (etag, etag.lstrip("W/"), etag.replace('"', ""), f"{etag}, {etag}"):
            h = FakeHandler({"If-None-Match": supplied})
            h.send_static(mod.index_pack(), "text/html; charset=utf-8", "no-cache")
            self.assertEqual(status_of(h), 304, f"与えた値: {supplied}")

    def test_head_sends_headers_only(self):
        h = FakeHandler({"Accept-Encoding": "gzip"}, method="HEAD")
        h.send_static(mod.index_pack(), "text/html; charset=utf-8", "no-cache")
        headers = headers_of(h)
        self.assertEqual(status_of(h), 200)
        self.assertEqual(h.body, b"")
        self.assertEqual(headers["Content-Length"], str(len(mod.index_pack()["gz"])))

    def test_vendor_gzips_xterm_js(self):
        h = FakeHandler({"Accept-Encoding": "gzip"})
        h.send_vendor(mod.XTERM_JS, "application/javascript; charset=utf-8")
        headers = headers_of(h)
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(headers["Cache-Control"], "public, max-age=86400")
        self.assertEqual(int(headers["Content-Length"]), len(h.body))
        self.assertLess(len(h.body), len(mod.XTERM_JS.encode("utf-8")))
        self.assertEqual(gzip.decompress(h.body).decode("utf-8"), mod.XTERM_JS)

    def test_not_modified_helper(self):
        self.assertTrue(mod.Handler.not_modified_for('W/"abc"', 'W/"abc"'))
        self.assertTrue(mod.Handler.not_modified_for('W/abc', 'W/"abc"'))
        self.assertTrue(mod.Handler.not_modified_for("*", 'W/"abc"'))
        self.assertFalse(mod.Handler.not_modified_for("", 'W/"abc"'))
        self.assertFalse(mod.Handler.not_modified_for('W/"other"', 'W/"abc"'))


if __name__ == "__main__":
    unittest.main()
