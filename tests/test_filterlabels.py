import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FilterLabelsTest(unittest.TestCase):
    def test_archived_label_clarified(self):
        # チェックで「アーカイブ済みも含める」ため、名称を紛らわしくしない。
        self.assertIn('<input id="archived" type="checkbox"> アーカイブ含む', SOURCE)
        self.assertIn('title="アーカイブしたセッションも一覧に含める"', SOURCE)


if __name__ == "__main__":
    unittest.main()
