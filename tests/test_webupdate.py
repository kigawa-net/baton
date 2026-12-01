import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class WebUpdateTest(unittest.TestCase):
    def test_index_html_version(self):
        html = baton.index_html()
        self.assertNotIn("__BATON_VERSION__", html)
        self.assertIn(f'const CLIENT_VERSION = "{baton.VERSION}"', html)
        self.assertIn('id="update-banner"', html)
        self.assertIn('id="update-now"', html)


if __name__ == "__main__":
    unittest.main()
