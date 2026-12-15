import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class HeaderElapsedTest(unittest.TestCase):
    def test_meta_shows_elapsed(self):
        # 実行中は経過時間もヘッダーに出す（一覧の行と同じ書式）。
        self.assertIn('const elapsed = active && session.busy ? " " + fmtElapsed(Date.now() - session.busy) : "";', SOURCE)
        self.assertIn('(active ? " · 実行中" + elapsed : "")', SOURCE)
        self.assertIn('"開始: " + new Date(session.busy).toLocaleString("ja-JP")', SOURCE)

    def test_full_text_in_tooltips(self):
        # 省略表示でもタイトル・ID・パス全体をツールチップで読める。
        self.assertIn('$("title").title = titleText + "（ダブルクリックで名前変更）";', SOURCE)
        self.assertIn('+ session.id + "\\n" + (session.directory || "");', SOURCE)


if __name__ == "__main__":
    unittest.main()
