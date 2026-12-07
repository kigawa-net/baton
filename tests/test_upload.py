import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


def multipart_body(boundary, fields):
    out = b""
    for name, filename, content in fields:
        out += b"--" + boundary + b"\r\n"
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            disp += f'; filename="{filename}"'
        out += disp.encode() + b"\r\nContent-Type: application/octet-stream\r\n\r\n"
        out += content + b"\r\n"
    return out + b"--" + boundary + b"--\r\n"


class ParseTest(unittest.TestCase):
    def test_files(self):
        body = multipart_body(b"wxyz", [
            ("note", None, "plain".encode()),
            ("file", "a.txt", "hello".encode()),
            ("file", "../../evil.txt", "x".encode()),
        ])
        files = baton.parse_multipart(body, "multipart/form-data; boundary=wxyz")
        self.assertEqual([(n, c) for n, c in files],
                         [("a.txt", b"hello"), ("../../evil.txt", b"x")])

    def test_binary_safe(self):
        blob = bytes(range(256)) * 100
        body = multipart_body(b"b1", [("file", "b.bin", blob)])
        files = baton.parse_multipart(body, "multipart/form-data; boundary=b1")
        self.assertEqual(files[0][1], blob)

    def test_not_multipart(self):
        with self.assertRaises(baton.RelayError):
            baton.parse_multipart(b"{}", "application/json")

    def test_empty(self):
        body = multipart_body(b"b2", [("note", None, "x".encode())])
        self.assertEqual(baton.parse_multipart(body, "multipart/form-data; boundary=b2"), [])


class SaveTest(unittest.TestCase):
    def test_roundtrip_and_sanitize(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = baton.upload_dir
            baton.upload_dir = lambda: Path(tmp)
            try:
                saved = baton.save_uploads([("a.txt", "hi".encode()), ("../../e.txt", "x".encode())])
            finally:
                baton.upload_dir = orig
            self.assertEqual(len(saved), 2)
            for entry in saved:
                p = Path(entry["path"])
                self.assertEqual(p.parent, Path(tmp))
                self.assertTrue(p.is_file())
            self.assertFalse((Path(tmp) / "e.txt").exists())

    def test_no_files_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.save_uploads([])

    def test_too_big_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = baton.upload_dir
            orig_max = baton.UPLOAD_MAX_BYTES
            baton.upload_dir = lambda: Path(tmp)
            baton.UPLOAD_MAX_BYTES = 10
            try:
                with self.assertRaises(baton.RelayError):
                    baton.save_uploads([("a.txt", b"0123456789ABC")])
            finally:
                baton.upload_dir = orig
                baton.UPLOAD_MAX_BYTES = orig_max


if __name__ == "__main__":
    unittest.main()
