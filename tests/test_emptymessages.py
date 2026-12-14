import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class EmptyChatMessagesTest(unittest.TestCase):
    def test_empty_session_hint(self):
        # 発言がまだ無いセッションは真っ白にせず、送信を促す。
        self.assertIn('if (!items.length) items.push({key: "__empty", sig: "empty"});', SOURCE)
        self.assertIn('item.key === "__empty"', SOURCE)
        self.assertIn("まだ発言がありません。下の入力欄から送信してください。", SOURCE)


if __name__ == "__main__":
    unittest.main()
