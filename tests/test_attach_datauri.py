"""添付: ~/dev の外のファイルは data: URI、~/dev の中は file: URI。"""
import importlib.machinery
import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_att", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_att", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class AttachTest(unittest.TestCase):
    def test_outside_dev_becomes_data_uri(self):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "a.jpg"
            f.write_bytes(b"\xff\xd8\xff")
            home = pathlib.Path(d) / "home"
            (home / "dev").mkdir(parents=True)
            with mock.patch.object(baton, "HOME", home):
                out = baton.resolve_attachments([str(f)], str(home / "dev"))
        self.assertTrue(out[0]["uri"].startswith("data:image/jpeg;base64,"))
        self.assertEqual(out[0]["name"], "a.jpg")

    def test_inside_dev_stays_file_uri(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            (home / "dev").mkdir()
            f = home / "dev" / "b.txt"
            f.write_text("x")
            with mock.patch.object(baton, "HOME", home):
                out = baton.resolve_attachments([str(f)], str(home / "dev"))
        self.assertTrue(out[0]["uri"].startswith("file://"))

    def test_upload_cache_inside_dev_becomes_data_uri(self):
        # k8s 版は XDG_CACHE_HOME が ~/dev 配下。アップロード置き場は pod に無いので data: URI
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            cache = home / "dev" / ".baton-cache"
            up = cache / "baton" / "uploads"
            up.mkdir(parents=True)
            f = up / "675afb79_d.png"
            f.write_bytes(b"\x89PNG")
            with mock.patch.object(baton, "HOME", home), \
                 mock.patch.dict(baton.os.environ, {"XDG_CACHE_HOME": str(cache)}):
                out = baton.resolve_attachments([str(f)], str(home / "dev"))
        self.assertTrue(out[0]["uri"].startswith("data:image/png;base64,"))


if __name__ == "__main__":
    unittest.main()
