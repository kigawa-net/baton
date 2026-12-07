import gzip
import importlib.machinery
import importlib.util
import io
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_gzip_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_gzip_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}


class FakeHandler(mod.Handler):
    def __init__(self, accept=None, method="GET"):
        self.headers = {"Accept-Encoding": accept} if accept is not None else {}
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


def handler_for(accept=None, method="GET"):
    h = FakeHandler(accept=accept, method=method)
    h.server = SimpleNamespace(cors=set())
    return h


class GzipResponseTest(unittest.TestCase):
    def test_large_json_is_gzipped(self):
        h = handler_for("gzip, deflate")
        payload = {"messages": [{"text": "あ" * 2000}]}
        h.send_payload(200, payload)
        headers = dict((e[1], e[2]) for e in h.sent if e[0] == "header")
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertIn("Accept-Encoding", headers.get("Vary", ""))
        self.assertEqual(headers["Content-Length"], str(len(h.body)))
        import json
        self.assertEqual(json.loads(gzip.decompress(h.body)), payload)

    def test_small_payload_is_plain(self):
        h = handler_for("gzip")
        h.send_payload(200, {"ok": True})
        headers = dict((e[1], e[2]) for e in h.sent if e[0] == "header")
        self.assertNotIn("Content-Encoding", headers)
        self.assertIn(b'"ok"', h.body)

    def test_no_accept_encoding(self):
        h = handler_for(None)
        h.send_payload(200, {"x": "y" * 4000})
        headers = dict((e[1], e[2]) for e in h.sent if e[0] == "header")
        self.assertNotIn("Content-Encoding", headers)

    def test_head_sends_headers_only(self):
        h = handler_for("gzip", method="HEAD")
        h.send_payload(200, {"x": "y" * 4000})
        self.assertEqual(h.body, b"")
        headers = dict((e[1], e[2]) for e in h.sent if e[0] == "header")
        self.assertGreater(int(headers["Content-Length"]), 0)

    def test_origin_added_to_vary(self):
        h = handler_for("gzip")
        h.server = SimpleNamespace(cors={"https://example.test"})
        h.headers["Origin"] = "https://example.test"
        h.send_payload(200, {"x": "y" * 4000})
        headers = dict((e[1], e[2]) for e in h.sent if e[0] == "header")
        vary = headers.get("Vary", "")
        self.assertIn("Accept-Encoding", vary)
        self.assertIn("Origin", vary)


class GzipWiringTest(unittest.TestCase):
    def test_imports_and_helper(self):
        self.assertIn("import gzip", SOURCE)
        self.assertIn("def accepts_gzip(self)", SOURCE)
        self.assertIn("gzip.compress(raw, 6)", SOURCE)


if __name__ == "__main__":
    unittest.main()
