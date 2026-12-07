import importlib.machinery
import importlib.util
import os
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


class SubpathTest(unittest.TestCase):
    def test_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, norm = baton.resolve_subpath(tmp, "")
            self.assertEqual(norm, ".")
            self.assertEqual(target, Path(tmp).resolve())

    def test_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, norm = baton.resolve_subpath(tmp, "a/b.txt")
            self.assertEqual(norm, "a/b.txt")
            self.assertEqual(target, Path(tmp).resolve() / "a/b.txt")

    def test_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ("../x", "a/../../x", "/etc/passwd", ".."):
                with self.assertRaises(baton.RelayError, msg=rel):
                    baton.resolve_subpath(tmp, rel)

    def test_absolute_inside_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            inner = str(Path(tmp).resolve() / "sub/file.txt")
            target, norm = baton.resolve_subpath(tmp, inner)
            self.assertEqual(norm, "sub/file.txt")

    def test_subdir_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "proj", "src"))
            Path(tmp, "proj", "src", "a.txt").write_text("x", encoding="utf-8")
            root = os.path.join(tmp, "proj")
            target, norm = baton.resolve_subpath(root, "src/a.txt")
            self.assertEqual(norm, "src/a.txt")
            data = baton.list_files(root, ".")
            self.assertEqual([e["name"] for e in data["entries"]], ["src"])
            with self.assertRaises(baton.RelayError):
                baton.resolve_subpath(root, "../other.txt")


class FileApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "docs"))
        Path(self.root, "docs", "a.txt").write_text("hello", encoding="utf-8")
        Path(self.root, "top.md").write_text("# t", encoding="utf-8")
        Path(self.root, "bin.dat").write_bytes(b"\x00\x01\x02")

    def tearDown(self):
        self.tmp.cleanup()

    def test_list(self):
        data = baton.list_files(self.root, ".")
        names = [(e["name"], e["dir"]) for e in data["entries"]]
        # ディレクトリ優先。
        self.assertEqual(names[0], ("docs", True))
        self.assertIn(("a.txt", False), [(e["name"], e["dir"]) for e in baton.list_files(self.root, "docs")["entries"]])

    def test_list_file_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.list_files(self.root, "top.md")

    def test_read(self):
        data = baton.read_text_file(self.root, "docs/a.txt")
        self.assertEqual(data["text"], "hello")
        self.assertEqual(data["size"], 5)
        self.assertGreater(data["mtime"], 0)

    def test_read_binary_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.read_text_file(self.root, "bin.dat")

    def test_read_missing_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.read_text_file(self.root, "nope.txt")

    def test_write_roundtrip(self):
        res = baton.write_text_file(self.root, "new/n.txt", "あいう")
        self.assertEqual(res["path"], "new/n.txt")
        self.assertEqual(baton.read_text_file(self.root, "new/n.txt")["text"], "あいう")

    def test_write_dir_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.write_text_file(self.root, "docs", "x")

    def test_write_escape_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.write_text_file(self.root, "../evil.txt", "x")

    def test_write_big_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.write_text_file(self.root, "big.txt", "x" * (baton.FILE_MAX_BYTES + 1))

    def test_medium_file_roundtrip(self):
        text = "あいう" * 700000
        res = baton.write_text_file(self.root, "mid.txt", text)
        self.assertEqual(res["size"], len(text.encode("utf-8")))
        self.assertEqual(baton.read_text_file(self.root, "mid.txt")["text"], text)

    def test_limit_text(self):
        self.assertIn("MB", baton.file_size_limit_text())


class RawFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        Path(self.root, "clip.mp4").write_bytes(b"\x00\x01\x02" * 100)
        Path(self.root, "a.txt").write_text("hello", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_raw_binary_ok(self):
        data, mime, name = baton.read_raw_file(self.root, "clip.mp4")
        self.assertEqual(data, b"\x00\x01\x02" * 100)
        self.assertEqual(mime, "video/mp4")
        self.assertEqual(name, "clip.mp4")

    def test_raw_text_mime(self):
        _, mime, _ = baton.read_raw_file(self.root, "a.txt")
        self.assertEqual(mime, "text/plain")

    def test_raw_missing_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.read_raw_file(self.root, "nope.mp4")

    def test_raw_dir_rejected(self):
        os.makedirs(os.path.join(self.root, "sub"))
        with self.assertRaises(baton.RelayError):
            baton.read_raw_file(self.root, "sub")

    def test_raw_escape_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.read_raw_file(self.root, "../evil.mp4")

    def test_raw_big_rejected(self):
        orig = baton.FILE_MAX_BYTES
        baton.FILE_MAX_BYTES = 10
        try:
            with self.assertRaises(baton.RelayError):
                baton.read_raw_file(self.root, "clip.mp4")
        finally:
            baton.FILE_MAX_BYTES = orig


class FileOpsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "docs"))
        Path(self.root, "docs", "a.txt").write_text("hello", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_move_roundtrip(self):
        res = baton.move_path(self.root, "docs/a.txt", "docs/b.txt")
        self.assertEqual(res, {"from": "docs/a.txt", "path": "docs/b.txt"})
        self.assertEqual(baton.read_text_file(self.root, "docs/b.txt")["text"], "hello")
        with self.assertRaises(baton.RelayError):
            baton.read_text_file(self.root, "docs/a.txt")

    def test_move_dest_exists_rejected(self):
        Path(self.root, "docs", "b.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(baton.RelayError) as ctx:
            baton.move_path(self.root, "docs/a.txt", "docs/b.txt")
        self.assertEqual(ctx.exception.status, 409)

    def test_move_escape_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.move_path(self.root, "docs/a.txt", "../evil.txt")
        with self.assertRaises(baton.RelayError):
            baton.move_path(self.root, "../evil.txt", "docs/a.txt")

    def test_delete_file(self):
        self.assertEqual(baton.delete_path(self.root, "docs/a.txt")["path"], "docs/a.txt")
        with self.assertRaises(baton.RelayError):
            baton.read_text_file(self.root, "docs/a.txt")

    def test_delete_missing_rejected(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.delete_path(self.root, "nope.txt")
        self.assertEqual(ctx.exception.status, 404)

    def test_delete_nonempty_dir_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.delete_path(self.root, "docs")

    def test_delete_empty_dir(self):
        os.makedirs(os.path.join(self.root, "empty"))
        self.assertEqual(baton.delete_path(self.root, "empty")["path"], "empty")

    def test_mkdir(self):
        self.assertEqual(baton.make_dirs(self.root, "new/sub")["path"], "new/sub")
        self.assertTrue(Path(self.root, "new", "sub").is_dir())
        with self.assertRaises(baton.RelayError) as ctx:
            baton.make_dirs(self.root, "new/sub")
        self.assertEqual(ctx.exception.status, 409)

    def test_mkdir_escape_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.make_dirs(self.root, "../evil")


class HtmlTest(unittest.TestCase):
    def test_wiring(self):
        html = baton.index_html()
        for needle in ('id="files"', 'id="filebox"', 'id="filelist"', 'id="filetext"',
                       'id="filepreview"', 'id="file-save"', '"/files?path="', '"/file?path="',
                       '"/raw?path="', '"/file"'):
            self.assertIn(needle, html)


if __name__ == "__main__":
    unittest.main()
