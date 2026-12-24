import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ArchiveHintTest(unittest.TestCase):
    def test_archive_explains_hidden_from_list(self):
        idx = SOURCE.index("async function toggleArchive(target, button)")
        block = SOURCE[idx:SOURCE.index("async function removeSession()", idx)]
        self.assertIn('const hidden = archived && !$("archived").checked;', block)
        self.assertIn("一覧から隠れます（「アーカイブ含む」で表示）", block)
        # ボタンの説明も状態で変える。
        self.assertIn('$("archive").title = session.archived', SOURCE)
        self.assertIn('"アーカイブを解除して一覧に戻す"', SOURCE)


if __name__ == "__main__":
    unittest.main()
