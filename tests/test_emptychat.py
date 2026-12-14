import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class EmptyChatTest(unittest.TestCase):
    def test_create_from_empty_chat(self):
        # 未選択の会話欄からも作成できる（初回起動の案内）。
        self.assertIn('class="empty chat-empty"', SOURCE)
        self.assertIn('class="primary empty-create"', SOURCE)
        self.assertIn('closest(".empty-create")', SOURCE)
        self.assertIn('"セッションがありません"', SOURCE)
        self.assertIn(".empty.chat-empty", SOURCE)


if __name__ == "__main__":
    unittest.main()
