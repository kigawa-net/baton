import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ListFeedbackTest(unittest.TestCase):
    def test_archive_and_delete_visible_in_list(self):
        # アーカイブ・削除は一覧へ戻るため、結果を一覧側にも出す（スマホ対策）。
        idx = SOURCE.index("async function toggleArchive(target)")
        block = SOURCE[idx:idx + 1200]
        self.assertIn("setListStatus(note);", block)
        idx = SOURCE.index("async function removeSession()")
        block = SOURCE[idx:idx + 900]
        self.assertIn('setListStatus("削除しました");', block)


if __name__ == "__main__":
    unittest.main()
