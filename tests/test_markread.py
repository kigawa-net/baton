import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class MarkAllReadRemovalTest(unittest.TestCase):
    def test_removed(self):
        # 「すべて既読」ボタンは10日間の利用統計で0回だったため削除（v0.10.513）。
        # 記録ラベルも削除する（過去の記録はラベルなしのキーとして残る）。
        self.assertNotIn('id="mark-read"', SOURCE)
        self.assertNotIn('$("mark-read").onclick', SOURCE)
        self.assertNotIn("function markAllRead(", SOURCE)
        self.assertNotIn('"ui:mark-all-read"', SOURCE)
        # スマホの一覧画面でも結果が見えるよう、サイドバーにも出す（エラー表示）。
        self.assertIn('id="list-status"', SOURCE)
        self.assertIn("function setListStatus(text, ms, danger, undo)", SOURCE)
        self.assertIn("setListStatus(text, 0, true);", SOURCE)
        self.assertIn("#list-status.danger", SOURCE)


if __name__ == "__main__":
    unittest.main()
