import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class QuickSwitchTest(unittest.TestCase):
    def test_count_in_title(self):
        # 何件あるか（絞り込み後/全体）をタイトルに出す。
        self.assertIn('id="quick-count"', SOURCE)
        self.assertIn('filterCountText(quickItems.length, (state.sessions || []).length)', SOURCE)

    def test_escape_anywhere(self):
        # 一覧項目にフォーカスがあっても Esc で閉じる。
        idx = SOURCE.index('document.getElementById("quick-dialog").addEventListener("keydown"')
        block = SOURCE[idx:idx + 400]
        self.assertIn('event.key === "Escape"', block)
        self.assertIn('$("quick-dialog").close();', block)


if __name__ == "__main__":
    unittest.main()
