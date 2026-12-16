import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ConfigScrollResetTest(unittest.TestCase):
    def test_tab_switch_resets_scroll(self):
        # タブを切り替えたら前のタブのスクロール位置を持ち越さない。
        idx = SOURCE.index("function showConfigTab(name)")
        block = SOURCE[idx:idx + 2500]
        self.assertIn("dialog.scrollTop = 0;", block)


if __name__ == "__main__":
    unittest.main()
