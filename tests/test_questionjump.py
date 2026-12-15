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

    def test_unrendered_question_still_jumps(self):
        # 描画範囲より古い質問でも、ボタンを出して表示を広げてから移動する。
        idx = SOURCE.index("function updateQuestionJump()")
        block = SOURCE[idx:idx + 900]
        self.assertIn("if (!el) { btn.classList.add(\"show\"); return; }", block)
        idx = SOURCE.index('$("qjump").onclick')
        block = SOURCE[idx:idx + 500]
        self.assertIn("ensureMessageRendered(at);", block)
        self.assertIn("flashMessage(message);", block)


if __name__ == "__main__":
    unittest.main()
