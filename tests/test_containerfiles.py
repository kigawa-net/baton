import importlib.machinery
import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
loader = importlib.machinery.SourceFileLoader("baton_containerfiles", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_containerfiles", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class FakeResponse:
    def __init__(self, body=b"", headers=None):
        self._body = body if isinstance(body, bytes) else body.encode("utf-8")
        self._pos = 0
        self.headers = headers or {}

    def read(self, n=-1):
        if n is None or n < 0:
            data = self._body[self._pos:]
            self._pos = len(self._body)
            return data
        data = self._body[self._pos:self._pos + n]
        self._pos += len(data)
        return data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass


class FakeConfigMixin:
    _FUNCS = ("backend_fs_list", "backend_fs_find", "backend_fs_read_text",
              "backend_fs_write_text", "backend_fs_raw")

    def setUp(self):
        self._orig_load = baton.load_backends
        self._orig_open = baton._backend_file_open
        self._orig_funcs = {name: getattr(baton, name) for name in self._FUNCS}
        baton.load_backends = lambda: {
            "default": "main",
            "order": ["main", "baton"],
            "backends": {
                "main": {"name": "main"},
                "baton": {"name": "baton", "url": "http://backend.test"},
                "localonly": {"name": "localonly"},
            },
        }

    def tearDown(self):
        baton.load_backends = self._orig_load
        baton._backend_file_open = self._orig_open
        for name, value in self._orig_funcs.items():
            setattr(baton, name, value)


class PathHelpersTest(unittest.TestCase):
    def test_remote_file_root(self):
        self.assertEqual(baton._remote_file_root("/home/a/b/", "/x"), "/home/a/b")
        self.assertEqual(baton._remote_file_root("", "/home/a"), "/home/a")
        self.assertEqual(baton._remote_file_root("/", "/x"), "/")
        with self.assertRaises(baton.RelayError):
            baton._remote_file_root("relative/dir", "/x")

    def test_remote_file_rel(self):
        root = "/home/kigawa/dev/proj"
        self.assertEqual(baton._remote_file_rel(root, "src/a.txt"), "src/a.txt")
        self.assertEqual(baton._remote_file_rel(root, "."), "")
        self.assertEqual(
            baton._remote_file_rel(root, root + "/README.md"), "README.md")
        for bad in ("../x", "a/../../x", "/etc/passwd"):
            with self.assertRaises(baton.RelayError, msg=bad):
                baton._remote_file_rel(root, bad)


class BackendNameTest(FakeConfigMixin, unittest.TestCase):
    def test_names(self):
        self.assertIsNone(baton.file_backend_name(""))
        # url の無い main も OpenCode のファイル API を通す（baton が pod のとき
        # ホストの main のファイルを見るため）。
        self.assertEqual(baton.file_backend_name("main"), "main")
        self.assertEqual(baton.file_backend_name("localonly"), "localonly")
        self.assertEqual(baton.file_backend_name("baton"), "baton")
        with self.assertRaises(baton.RelayError) as cm:
            baton.file_backend_name("missing")
        self.assertEqual(cm.exception.status, 404)

    def test_single_connection_keeps_main_local(self):
        orig = baton.load_backends
        baton.load_backends = lambda: None
        try:
            self.assertIsNone(baton.file_backend_name(""))
            self.assertIsNone(baton.file_backend_name("main"))
            with self.assertRaises(baton.RelayError) as cm:
                baton.file_backend_name("baton")
            self.assertEqual(cm.exception.status, 404)
        finally:
            baton.load_backends = orig


class BackendFsTest(FakeConfigMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.calls = []

    def opener(self, responses):
        queue = list(responses)

        def fake_open(backend_name, path, method="GET", data=None, headers=None, timeout=60.0):
            self.calls.append({"backend": backend_name, "path": path, "method": method,
                               "data": data, "headers": dict(headers or {})})
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        baton._backend_file_open = fake_open

    def test_list_maps_entries(self):
        self.opener([FakeResponse(json.dumps({"data": [
            {"path": "a.txt", "type": "file"},
            {"path": "docs/", "type": "directory"},
        ]}))])
        result = baton.backend_fs_list("baton", "/home/kigawa/dev/proj", ".")
        self.assertEqual(result["path"], ".")
        self.assertEqual(result["entries"], [
            {"name": "docs", "dir": True},
            {"name": "a.txt", "dir": False},
        ])
        self.assertIn("location%5Bdirectory%5D=%2Fhome%2Fkigawa%2Fdev%2Fproj",
                      self.calls[0]["path"])

    def test_read_text(self):
        self.opener([FakeResponse(b"hello", {
            "Content-Length": "5",
            "Last-Modified": "Wed, 23 Dec 2026 04:00:00 GMT",
        })])
        result = baton.backend_fs_read_text("baton", "/home/kigawa/dev/proj", "README.md")
        self.assertEqual(result["path"], "README.md")
        self.assertEqual(result["size"], 5)
        self.assertEqual(result["text"], "hello")
        self.assertGreater(result["mtime"], 0)
        self.assertTrue(self.calls[0]["path"].startswith("/api/fs/read/README.md?"))

    def test_read_text_rejects_binary_and_large(self):
        self.opener([FakeResponse(b"a\x00b", {"Content-Length": "3"})])
        with self.assertRaises(baton.RelayError) as cm:
            baton.backend_fs_read_text("baton", "/home/kigawa/dev/proj", "bin.dat")
        self.assertIn("バイナリ", str(cm.exception))
        self.opener([FakeResponse(b"x", {"Content-Length": str(baton.FILE_MAX_BYTES + 1)})])
        with self.assertRaises(baton.RelayError) as cm:
            baton.backend_fs_read_text("baton", "/home/kigawa/dev/proj", "big.txt")
        self.assertIn("大きすぎ", str(cm.exception))

    def test_write_text_uses_octet_stream(self):
        self.opener([FakeResponse(b"{}")])
        result = baton.backend_fs_write_text("baton", "/home/kigawa/dev/proj", "a.txt", "hi")
        self.assertEqual(result, {"path": "a.txt", "size": 2})
        call = self.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["data"], b"hi")
        self.assertEqual(call["headers"]["Content-Type"], "application/octet-stream")
        self.assertIn("/api/experimental/fs/write?", call["path"])

    def test_raw_range_and_cap(self):
        self.opener([
            FakeResponse(b"a", {"Content-Range": "bytes 0-0/100",
                                "Content-Type": "video/mp4", "Content-Length": "1"}),
            FakeResponse(b"abcd", {"Content-Type": "video/mp4"}),
        ])
        orig_max = baton.RANGE_MAX_BYTES
        baton.RANGE_MAX_BYTES = 4
        try:
            result = baton.backend_fs_raw(
                "baton", "/home/kigawa/dev/proj", "demo.mp4", "bytes=0-50")
        finally:
            baton.RANGE_MAX_BYTES = orig_max
        self.assertEqual(result["range"], (0, 3))
        self.assertEqual(result["total"], 100)
        self.assertEqual(result["data"], b"abcd")
        self.assertEqual(result["mime"], "video/mp4")
        self.assertEqual(self.calls[1]["headers"]["Range"], "bytes=0-3")

    def test_raw_range_out_of_bounds(self):
        self.opener([FakeResponse(b"a", {"Content-Range": "bytes 0-0/10"})])
        result = baton.backend_fs_raw(
            "baton", "/home/kigawa/dev/proj", "demo.mp4", "bytes=100-200")
        self.assertEqual(result, {"not_satisfiable": 10})

    def test_raw_without_range(self):
        self.opener([FakeResponse(b"hello", {"Content-Type": "text/plain",
                                             "Content-Length": "5"})])
        result = baton.backend_fs_raw("baton", "/home/kigawa/dev/proj", "a.txt")
        self.assertEqual(result["data"], b"hello")
        self.assertIsNone(result["range"])
        self.assertEqual(result["total"], 5)

    def test_locate_direct_and_search(self):
        baton.backend_fs_list = lambda backend, root, rel: {
            "path": ".", "entries": [{"name": "demo.mp4", "dir": False}]}
        baton.backend_fs_find = lambda backend, root, query, limit: []
        result = baton.locate_backend_path(
            "baton", "/home/kigawa/dev/proj", "demo.mp4")
        self.assertEqual(result["matches"][0]["path"], "/home/kigawa/dev/proj/demo.mp4")
        self.assertFalse(result["matches"][0]["dir"])

        baton.backend_fs_list = lambda backend, root, rel: {"path": ".", "entries": []}
        baton.backend_fs_find = lambda backend, root, query, limit: [
            {"path": "out/demo.mp4", "type": "file"}]
        result = baton.locate_backend_path(
            "baton", "/home/kigawa/dev/proj", "/home/kigawa/dev/proj/old/demo.mp4")
        self.assertEqual(result["matches"][0]["path"],
                         "/home/kigawa/dev/proj/out/demo.mp4")
        self.assertTrue(result["searched"])

class RouteTest(FakeConfigMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(
            directory="/home/kigawa/dev", token="", require_email="", cors=set())
        self.handler.headers = {}
        self.handler.command = "GET"
        self.handler.send_payload = lambda status, payload, *a, **kw: self.sent.append(
            {"status": status, "payload": payload})
        self.handler.send_file_bytes = lambda body, mime, name, total, **kw: self.sent.append(
            {"body": body, "mime": mime, "name": name, "total": total, **kw})
        self.handler.send_file_range_error = lambda total: self.sent.append(
            {"range_error": total})

    def test_files_uses_backend(self):
        baton.backend_fs_list = lambda backend, root, rel: {"path": rel, "entries": []}
        baton._get_files(self.handler, {
            "path": ["."], "dir": ["/home/kigawa/dev/proj"], "backend": ["baton"]})
        payload = self.sent[-1]["payload"]
        self.assertEqual(payload["root"], "/home/kigawa/dev/proj")

    def test_raw_forwards_range(self):
        self.handler.headers = {"Range": "bytes=0-9"}
        baton.backend_fs_raw = lambda backend, root, rel, rng: {
            "data": b"0123456789", "mime": "video/mp4", "name": "a.mp4",
            "total": 100, "range": (0, 9)}
        baton._get_raw(self.handler, {
            "path": ["a.mp4"], "dir": ["/home/kigawa/dev/proj"], "backend": ["baton"]})
        sent = self.sent[-1]
        self.assertEqual(sent["body"], b"0123456789")
        self.assertEqual(sent["total"], 100)
        self.assertEqual(sent["content_range"], (0, 9))

    def test_file_get_and_save_use_backend(self):
        baton.backend_fs_read_text = lambda backend, root, rel: {
            "path": rel, "size": 2, "mtime": 0, "text": "hi"}
        baton._get_file(self.handler, {
            "path": ["a.txt"], "dir": ["/home/kigawa/dev/proj"], "backend": ["baton"]})
        self.assertEqual(self.sent[-1]["payload"]["text"], "hi")

        seen = {}
        baton.backend_fs_write_text = lambda backend, root, rel, text: (
            seen.update(backend=backend, rel=rel, text=text) or {"path": rel, "size": len(text)})
        baton._post_file(self.handler, {
            "path": "a.txt", "text": "hello", "dir": "/home/kigawa/dev/proj",
            "backend": "baton"})
        self.assertEqual(seen, {"backend": "baton", "rel": "a.txt", "text": "hello"})

    def test_mutations_rejected_for_backend(self):
        for backend in ("baton", "main"):
            with self.assertRaises(baton.RelayError, msg=backend):
                baton._post_file_move(self.handler, {
                    "from": "a", "to": "b", "dir": "/home/kigawa/dev/proj", "backend": backend})
            with self.assertRaises(baton.RelayError, msg=backend):
                baton._delete_file(self.handler, {
                    "path": "a", "dir": "/home/kigawa/dev/proj", "backend": backend})

    def test_main_files_use_opencode_api(self):
        seen = {}
        baton.backend_fs_list = lambda backend, root, rel: (
            seen.update(backend=backend, root=root, rel=rel) or {"path": rel, "entries": []})
        baton._get_files(self.handler, {
            "path": ["."], "dir": ["/home/kigawa/dev/hal/lf"], "backend": ["main"]})
        self.assertEqual(seen, {"backend": "main", "root": "/home/kigawa/dev/hal/lf", "rel": "."})


class ClientWiringTest(unittest.TestCase):
    def test_backend_param_is_passed(self):
        self.assertIn("function fileBackendName()", SOURCE)
        self.assertIn('return backend ? "&backend="', SOURCE)
        self.assertIn("!fileUI.forceEdit && !fileBackendName()", SOURCE)
        self.assertIn("+ fileBackendParam()", SOURCE)
        self.assertIn("backend: fileBackendName() || undefined", SOURCE)
        self.assertIn("entry.size == null ? \"\" : fmtSize(entry.size)", SOURCE)


if __name__ == "__main__":
    unittest.main()
