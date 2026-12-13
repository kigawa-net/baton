import importlib.machinery
import importlib.util
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module():
    loader = importlib.machinery.SourceFileLoader("baton_inline_mod", str(ROOT / "baton"))
    spec = importlib.util.spec_from_loader("baton_inline_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class InlineScriptSyntaxTest(unittest.TestCase):
    """配信する HTML に埋め込む JS 全体が構文エラーを含まないことを確かめる。

    部分ごとの文字列テストでは、括弧の閉じ忘れなどで画面が真っ白になる
    事故を検出できない。node --check で丸ごと検査する。"""

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_inline_script_parses(self):
        mod = load_module()
        html = mod.index_html()
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertTrue(scripts, "inline script not found")
        with tempfile.TemporaryDirectory() as tmp:
            for index, script in enumerate(scripts):
                path = Path(tmp) / f"inline{index}.js"
                path.write_text(script, encoding="utf-8")
                result = subprocess.run(["node", "--check", str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0,
                                 f"script {index}: {result.stderr}")

    def test_version_placeholder_replaced(self):
        # __BATON_VERSION__ が残るとクライアント側の版判定が壊れる。
        mod = load_module()
        html = mod.index_html()
        self.assertNotIn("__BATON_VERSION__", html)
        self.assertIn('const CLIENT_VERSION = "' + mod.VERSION + '"', html)


if __name__ == "__main__":
    unittest.main()
