import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class MobileFileToolbarTest(unittest.TestCase):
    def test_single_row_scroll_on_mobile(self):
        # ボタンが多いファイルのツールバーは、スマホでは折り返さず横スクロールにする。
        self.assertIn("#filebox .termbar { flex-wrap:nowrap; overflow-x:auto; -webkit-overflow-scrolling:touch; }", SOURCE)
        self.assertIn("#filebox .termbar > * { flex:none; }", SOURCE)
        self.assertIn("#filebox .termbar #file-jump { flex:1 0 150px; min-width:150px; }", SOURCE)

    def test_search_clear_label(self):
        # × だけのボタンにも読み上げ用の名前を付ける。
        self.assertIn('aria-label="検索をクリア"', SOURCE)


if __name__ == "__main__":
    unittest.main()
