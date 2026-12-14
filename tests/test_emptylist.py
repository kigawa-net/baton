import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class EmptyListCreateTest(unittest.TestCase):
    def test_create_button_when_empty(self):
        # 1件も無いときは一覧からそのまま作成できる。
        idx = SOURCE.index("if (!totalCount) {")
        block = SOURCE[idx:idx + 600]
        self.assertIn('create.textContent = "＋ セッションを作成";', block)
        self.assertIn("openCreateModal();", block)


if __name__ == "__main__":
    unittest.main()
