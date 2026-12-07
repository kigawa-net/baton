import importlib.machinery
import importlib.util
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


class ParseRangeTest(unittest.TestCase):
    def test_none(self):
        self.assertIsNone(baton.parse_range(None, 100))
        self.assertIsNone(baton.parse_range("", 100))
        self.assertIsNone(baton.parse_range("bytes=0-99,200-299", 1000))

    def test_simple(self):
        self.assertEqual(baton.parse_range("bytes=0-99", 1000), (0, 99))
        self.assertEqual(baton.parse_range("bytes=500-", 1000), (500, 999))
        self.assertEqual(baton.parse_range("bytes=0-", 1000), (0, 999))

    def test_clamp(self):
        self.assertEqual(baton.parse_range("bytes=900-2000", 1000), (900, 999))

    def test_suffix(self):
        self.assertEqual(baton.parse_range("bytes=-100", 1000), (900, 999))
        self.assertEqual(baton.parse_range("bytes=-2000", 1000), (0, 999))

    def test_invalid(self):
        self.assertIsNone(baton.parse_range("items=0-99", 1000))
        self.assertIsNone(baton.parse_range("bytes=abc-def", 1000))
        self.assertIsNone(baton.parse_range("bytes=100-50", 1000))
        self.assertIsNone(baton.parse_range("bytes=-0", 1000))

    def test_unsatisfiable(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.parse_range("bytes=1000-2000", 1000)
        self.assertEqual(ctx.exception.status, 416)


class ReadRawSliceTest(unittest.TestCase):
    def test_slice(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "clip.mp4"
            target.write_bytes(bytes(range(256)) * 4)
            data, size, mime, name = baton.read_raw_slice(tmp, "clip.mp4", 10, 19)
            self.assertEqual(size, 1024)
            self.assertEqual(data, bytes(range(10, 20)))
            self.assertEqual(mime, "video/mp4")
            self.assertEqual(name, "clip.mp4")
            head, _, _, _ = baton.read_raw_slice(tmp, "clip.mp4", 0, 1023)
            self.assertEqual(len(head), 1024)

    def test_slice_bad_range(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.bin").write_bytes(b"0123456789")
            with self.assertRaises(baton.RelayError):
                baton.read_raw_slice(tmp, "a.bin", 10, 20)


if __name__ == "__main__":
    unittest.main()
