import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class NextButtonWiringTest(unittest.TestCase):
    def test_button_in_filter_row(self):
        # 「送ったら次へ」が最多フロー（30秒以内に692回・p50 5.7秒）で、
        # キーボード（j/k）は利用統計0回＝マウス操作のみのため、一覧にボタンを出す。
        self.assertIn('<button id="next-session" class="secondary"', SOURCE)
        self.assertIn("一覧の次のセッションを開く", SOURCE)
        # フィルタ行の常時表示部分（折りたたみの中には入れない）。
        idx = SOURCE.index('<span id="filter-count"')
        block = SOURCE[idx:idx + 400]
        self.assertIn("next-session", block)
        self.assertNotIn("filter-opts", block[:block.index("next-session")])

    def test_click_moves_and_opens(self):
        idx = SOURCE.index("function goNextSession(key) {")
        block = SOURCE[idx:idx + 300]
        self.assertIn("usageRecord(localStorage, key);", block)
        self.assertIn("moveKbSelection(1, false);", block)
        self.assertIn("activateKbSelection();", block)
        # 一覧の上と送信欄の 2 箇所から同じ処理を呼ぶ。
        self.assertIn('$("next-session").onclick = () => goNextSession("ui:next");', SOURCE)

    def test_send_row_has_next_too(self):
        # 送信直後に次へ（利用統計で最多のフロー）なので、送信欄にも置く。
        self.assertIn('<button id="next-after-send" class="secondary"', SOURCE)
        idx = SOURCE.index("$('next-after-send').onclick".replace("'", '"'))
        block = SOURCE[idx:idx + 120]
        self.assertIn('goNextSession("ui:next-send");', block)
        # 導線ごとに分けて数える（一覧の上とは別キー）。
        self.assertIn('"ui:next-send": "送信欄の次へ",', SOURCE)
        # 処理は共通の関数。
        self.assertIn("function goNextSession(key) {", SOURCE)

    def test_keyboard_counter_not_polluted(self):
        # ボタン経由ではキーボード操作（ui:listkey）を数えない（監査の純度）。
        idx = SOURCE.index("function moveKbSelection(delta, recordKey = true)")
        block = SOURCE[idx:idx + 600]
        self.assertIn("if (recordKey) {", block)
        self.assertIn('usageRecord(localStorage, "ui:listkey");', block)
        # 計測ラベルは両方とも残す。
        self.assertIn('"ui:listkey": "一覧のキー操作", "ui:next": "一覧の次へ",', SOURCE)


if __name__ == "__main__":
    unittest.main()
