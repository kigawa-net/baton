import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SearchClearFocusTest(unittest.TestCase):
    def test_clear_returns_focus(self):
        # 消したあとすぐ打ち直せるよう、検索欄へフォーカスを戻す。
        self.assertIn('$("search-clear").onclick = () => clearListFilters(true);', SOURCE)
        self.assertIn("clear.onclick = () => clearListFilters(true);", SOURCE)
        idx = SOURCE.index("function clearListFilters(focusSearch)")
        block = SOURCE[idx:idx + 900]
        self.assertIn("if (focusSearch) {", block)
        self.assertIn('$("search").focus({ preventScroll: true });', block)


if __name__ == "__main__":
    unittest.main()
