"""「次へ」ボタンの撤去（v0.10.503/504）。

利用統計で、送信欄の「次へ →」（v0.10.464 追加）は 1 回（強調しても 0 回）、
一覧の上の「次へ →」（v0.10.455 追加）は 2 回で、4 日間とも 12/19 以降は 0 回
だった。一方「送信 → 30秒以内の次のセッション選択」は 137 回/日あるが、
**マウスの行クリックが主導線**で、順番の「次」は使われていない。
一覧のキーボード操作（j/k/Home/End/Enter）は隠れた機能なので残す。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class NextButtonWiringTest(unittest.TestCase):
    def test_buttons_are_removed(self):
        # 送信欄（503）と一覧の上（504）の「次へ」は両方削除。ボタン専用の
        # goNextSession とラベルも残さない。
        self.assertNotIn('id="next-session"', SOURCE)
        self.assertNotIn('id="next-after-send"', SOURCE)
        self.assertNotIn("goNextSession", SOURCE)
        self.assertNotIn('"ui:next"', SOURCE)
        self.assertNotIn('"ui:next-send"', SOURCE)

    def test_keyboard_navigation_remains(self):
        # 一覧のキーボード操作は隠れた機能なので残す（画面を占有しない）。
        self.assertIn("function moveKbSelection(delta, recordKey = true)", SOURCE)
        self.assertIn("function activateKbSelection()", SOURCE)
        self.assertIn("function kbMoveIndex(ids, at, delta)", SOURCE)
        self.assertIn('"ui:listkey": "一覧のキー操作",', SOURCE)

    def test_keyboard_counter_not_polluted(self):
        # ボタン経由ではキーボード操作（ui:listkey）を数えない（監査の純度）。
        idx = SOURCE.index("function moveKbSelection(delta, recordKey = true)")
        block = SOURCE[idx:idx + 600]
        self.assertIn("if (recordKey) {", block)
        self.assertIn('usageRecord(localStorage, "ui:listkey");', block)


if __name__ == "__main__":
    unittest.main()