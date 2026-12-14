import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class LogRegionTest(unittest.TestCase):
    def test_region_and_focus(self):
        # 会話はキーボードで辿れる領域にする（ページ内移動・スクロール用）。
        self.assertIn('<div id="log" class="log" role="region" aria-label="会話" tabindex="0">', SOURCE)
        self.assertIn("#log:focus-visible", SOURCE)


if __name__ == "__main__":
    unittest.main()
