import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SearchClearFocusTest(unittest.TestCase):
    def test_clear_returns_focus(self):
        # 消したあとすぐ打ち直せるよう、検索欄へフォーカスを戻す。
        self.assertIn('$("search-clear").onclick = () => clearSearchText(true);', SOURCE)
        self.assertIn("clear.onclick = () => clearListFilters(true);", SOURCE)
        idx = SOURCE.index("function clearSearchText(focusSearch)")
        block = SOURCE[idx:idx + 700]
        self.assertIn("if (focusSearch) {", block)
        self.assertIn('$("search").focus({ preventScroll: true });', block)

    def test_clear_text_keeps_filters(self):
        # ×/Esc は検索語だけを消し、未読・実行中の絞り込みは残す。
        idx = SOURCE.index("function clearSearchText(focusSearch)")
        block = SOURCE[idx:idx + 500]
        self.assertNotIn("setRunningOnly", block)
        self.assertNotIn("setUnreadOnly", block)
        self.assertIn("applySessionSearch();", block)
        idx = SOURCE.index('$("search").addEventListener("keydown"')
        self.assertIn("clearSearchText(false);", SOURCE[idx:idx + 300])
        # 「条件をクリア」は従来どおり絞り込みも外す。
        idx = SOURCE.index("function clearListFilters(focusSearch)")
        block = SOURCE[idx:idx + 500]
        self.assertIn("setRunningOnly(false);", block)
        self.assertIn("setUnreadOnly(false);", block)


if __name__ == "__main__":
    unittest.main()
