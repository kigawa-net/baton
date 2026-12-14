import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class QuestionJumpTest(unittest.TestCase):
    def test_jump_button(self):
        # 回答待ちの質問が画面外にあるとき、送信欄の上にジャンプボタンを出す。
        self.assertIn('id="qjump"', SOURCE)
        self.assertIn("function pendingQuestionMessage()", SOURCE)
        self.assertIn("function updateQuestionJump()", SOURCE)
        self.assertIn('$("qjump").onclick', SOURCE)
        self.assertIn("flashMessage(message);", SOURCE)
        self.assertIn("updateQuestionJump();", SOURCE)
        self.assertIn("#qjump.show", SOURCE)
        self.assertIn('"ui:qjump": "回答待ちへ移動"', SOURCE)


if __name__ == "__main__":
    unittest.main()
