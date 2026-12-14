import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class LogBottomCountTest(unittest.TestCase):
    def test_counts_new_messages(self):
        # 上を読んでいる間に増えた発言数をボタンに出す。
        self.assertIn('btn.textContent = added ? "⬇ 最新 (" + added + ")" : "⬇ 最新";', SOURCE)
        self.assertIn("const added = Math.max(0, total - (state.bottomMsgCount || 0));", SOURCE)
        # 最下部では基準を更新し、セッション切替直後は新着として数えない。
        self.assertIn("state.bottomMsgCount = total;", SOURCE)
        self.assertIn("state.bottomSeenFor = sid;", SOURCE)
        self.assertIn("bottomMsgCount: 0, bottomSeenFor: null", SOURCE)


if __name__ == "__main__":
    unittest.main()
