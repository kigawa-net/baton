import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class LiveStatusTest(unittest.TestCase):
    def test_status_is_live_region(self):
        # 送信結果や失敗は読み上げられるようにする。
        self.assertIn('<span id="status" class="muted" role="status" aria-live="polite"></span>', SOURCE)
        self.assertIn('<div id="file-status" class="muted" role="status" aria-live="polite"></div>', SOURCE)
        # リクエストエラーは即時通知。
        self.assertIn('<div id="err-banner" role="alert" style="display:none">', SOURCE)
        # 読んだら閉じられる（次のエラーでまた出る）。
        self.assertIn('id="err-banner-close"', SOURCE)
        self.assertIn('$("err-banner-close").onclick = () => {', SOURCE)
        self.assertIn('<span id="term-status" class="muted" role="status" aria-live="polite">未接続</span>', SOURCE)

    def test_set_status_skips_same_text(self):
        idx = SOURCE.index("function setStatus(text)")
        block = SOURCE[idx:idx + 350]
        self.assertIn("if (el.textContent !== next) el.textContent = next;", block)

    def test_mark_read_shows_count(self):
        idx = SOURCE.index('markBtn.disabled = !unreadTotal;')
        block = SOURCE[idx:idx + 500]
        self.assertIn('markBtn.textContent = unreadTotal ? "すべて既読 (" + unreadTotal + ")" : "すべて既読";', block)

    def test_err_banner_dismiss_sticks_until_recovery(self):
        idx = SOURCE.index("function showErrBanner(error)")
        block = SOURCE[idx:idx + 500]
        self.assertIn("if (state.errDismissed) return;", block)
        self.assertIn('const label = $("err-banner-text");', SOURCE)
        # 接続が戻ったら閉じた状態を解除する。
        idx = SOURCE.index("state.apiFails = 0;")
        self.assertIn("state.errDismissed = false;", SOURCE[idx:idx + 200])

    def test_usage_reset_confirms(self):
        idx = SOURCE.index('$("usage-reset").onclick')
        block = SOURCE[idx:idx + 600]
        self.assertIn("if (!confirm(", block)
        self.assertIn("元に戻せません", block)
        self.assertIn('setStatus("利用状況をリセットしました");', block)

    def test_confirmed_permission_guidance(self):
        # ブロック済みのときは待たずに、直し方を伝える。
        idx = SOURCE.index("async function toggleNotify()")
        block = SOURCE[idx:idx + 600]
        self.assertIn('if (Notification.permission === "denied") {', block)
        self.assertIn("ブラウザの設定でこのサイトの通知を許可してください", block)


if __name__ == "__main__":
    unittest.main()
