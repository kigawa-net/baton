import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def function_block(name):
    start = SOURCE.index("function " + name)
    end = SOURCE.index("\nfunction ", start + 1)
    return SOURCE[start:end]


class WakingQuietTest(unittest.TestCase):
    """pod 起動待ちは帯を出さず、静かなステータス表示に留める（起動の隠蔽）。"""

    def test_waking_banner_does_not_touch_banner(self):
        # 帯（err-banner）は使わない。内容はキャッシュ表示が担う。
        block = function_block("showWakingBanner")
        self.assertNotIn("err-banner", block)
        self.assertIn("setStatus(", block)

    def test_success_hides_waking_status(self):
        # 起動が完了したら静かな表示を消す（ほかのステータスは壊さない）。
        idx = SOURCE.index("state.apiFails = 0;\n    state.errDismissed = false;")
        block = SOURCE[idx:idx + 120]
        self.assertIn("hideWakingStatus()", block)

    def test_offline_bar_is_accurate_while_waking(self):
        # 起動待ちの間は「停止中・送信すると起動」ではなく、起動後の自動更新を伝える。
        block = function_block("showOfflineBar")
        self.assertIn("data.waking", block)
        self.assertIn("起動後に自動で更新します", block)

    def test_waking_retry_keeps_auto_retry(self):
        # 静かになっても自動再試行はそのまま（10分上限）。
        self.assertIn("showWakingBanner(error.message)", SOURCE)
        self.assertIn("wakingRetryAllowed(wakingStartedAt, Date.now())", SOURCE)


if __name__ == "__main__":
    unittest.main()
