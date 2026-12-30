import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ListFeedbackTest(unittest.TestCase):
    def test_archive_and_delete_visible_in_list(self):
        # アーカイブ・削除は一覧へ戻るため、結果を一覧側にも出す（スマホ対策）。
        idx = SOURCE.index("async function toggleArchive(target, button)")
        block = SOURCE[idx:SOURCE.index("async function removeSession()", idx)]
        # 元に戻すボタンを添える（復元導線が0回のため）。
        self.assertIn("setListStatus(note, LIST_UNDO_MS, undefined, {", block)
        self.assertIn('label: archived ? "元に戻す" : "アーカイブに戻す",', block)
        idx = SOURCE.index("async function removeSession()")
        block = SOURCE[idx:idx + 1100]
        # 削除の結果を一覧側にも出す（専用 pod の削除報告が付くことがある）。
        self.assertIn('setListStatus("削除しました" + podNote2);', block)


if __name__ == "__main__":
    unittest.main()
