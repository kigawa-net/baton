import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class HeaderElapsedTest(unittest.TestCase):
    def test_meta_shows_elapsed(self):
        # 実行中は経過時間もヘッダーに出す（一覧の行と同じ書式）。
        self.assertIn('const elapsed = active && session.busy ? " " + fmtElapsed(Date.now() - session.busy) : "";', SOURCE)
        self.assertIn('(active ? " · 実行中" + elapsed : "")', SOURCE)
        self.assertIn('$("meta").title = "開始: "', SOURCE)


if __name__ == "__main__":
    unittest.main()
