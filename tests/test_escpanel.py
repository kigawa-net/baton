import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class EscPanelTest(unittest.TestCase):
    def test_escape_closes_panels(self):
        # 入力欄にフォーカスが無いときは Esc でファイル/ターミナルを閉じる。
        idx = SOURCE.index('  if (event.key === "Escape") {\n    // 開いているパネルを Esc で閉じる')
        block = SOURCE[idx:idx + 400]
        self.assertIn("closeTerminal();", block)
        self.assertIn("closeFiles();", block)
        self.assertIn("メニュー・ダイアログ・ファイル/ターミナルを閉じる", SOURCE)


if __name__ == "__main__":
    unittest.main()
