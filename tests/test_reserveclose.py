import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ReserveCloseTest(unittest.TestCase):
    def test_close_button_hides_form(self):
        self.assertIn('<button id="reserve-close" class="secondary" title="予約フォームを閉じる（入力は残ります）">閉じる</button>', SOURCE)
        idx = SOURCE.index("function closeReserveForm(opts)")
        block = SOURCE[idx:idx + 300]
        self.assertIn('$("reservebox").style.display = "none";', block)
        self.assertIn('reserveStatus("");', block)
        self.assertIn('$("reserve-close").onclick = closeReserveForm;', SOURCE)

    def test_closes_without_stealing_focus_on_switch(self):
        # セッション切替から閉じるときは、スマホでキーボードを出さない。
        idx = SOURCE.index("function closeReserveForm(opts)")
        block = SOURCE[idx:idx + 300]
        self.assertIn("if (!opts || opts.focus !== false) focusComposer();", block)
        self.assertIn('if (changed && $("reservebox").style.display !== "none") closeReserveForm({focus: false});', SOURCE)

    def test_escape_closes_form(self):
        idx = SOURCE.index('$("reservebox").addEventListener("keydown"')
        block = SOURCE[idx:idx + 300]
        self.assertIn('event.key === "Escape"', block)
        self.assertIn("closeReserveForm();", block)

    def test_form_status_is_live(self):
        # 予約・定期送信・設定の結果を読み上げ可能にする。
        self.assertIn('<div id="reserve-status" class="muted" role="status" aria-live="polite"></div>', SOURCE)
        self.assertIn('<div id="sched-status" class="muted" role="status" aria-live="polite"></div>', SOURCE)
        self.assertIn('<div id="config-status" class="muted" role="status" aria-live="polite"></div>', SOURCE)


if __name__ == "__main__":
    unittest.main()
