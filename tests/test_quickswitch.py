import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class QuickSwitchTest(unittest.TestCase):
    def test_count_in_title(self):
        # 何件あるか（絞り込み後/全体）をタイトルに出す。全体は全セッション基準。
        self.assertIn('id="quick-count"', SOURCE)
        self.assertIn('const total = (state.allSessions.length ? state.allSessions : state.sessions || []).length;', SOURCE)
        self.assertIn("filterCountText(quickItems.length, total)", SOURCE)

    def test_unread_and_draft_markers(self):
        # 一覧と同じく実行中 ▶・未読 ●・下書きを出す。
        self.assertIn('(unread ? "● " : "")', SOURCE)
        self.assertIn('(draft ? " · 下書き" : "")', SOURCE)

    def test_escape_anywhere(self):
        # 一覧項目にフォーカスがあっても Esc で閉じる。
        idx = SOURCE.index('document.getElementById("quick-dialog").addEventListener("keydown"')
        block = SOURCE[idx:idx + 400]
        self.assertIn('event.key === "Escape"', block)
        self.assertIn('$("quick-dialog").close();', block)


if __name__ == "__main__":
    unittest.main()
