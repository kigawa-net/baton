import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def function_block(name):
    start = SOURCE.index("function " + name)
    end = SOURCE.index("\nfunction ", start + 1)
    return SOURCE[start:end]


class WakingQuietTest(unittest.TestCase):
    """pod 起動中は、帯もステータスも出さない（起動の隠蔽）。"""

    def test_no_waking_status_display(self):
        # 自動再試行の間の静かな表示も止めた（表示関数ごと消す）。
        self.assertNotIn("showWakingBanner", SOURCE)
        self.assertNotIn("hideWakingStatus", SOURCE)
        self.assertNotIn("起動したら自動で表示します", SOURCE)

    def test_retry_still_runs_silently(self):
        # 静かになっても自動再試行はそのまま（10分上限・2.5秒間隔）。
        idx = SOURCE.index("wakingRetryAllowed(wakingStartedAt, Date.now())")
        block = SOURCE[idx:idx + 240]
        self.assertIn("setTimeout(resolve, 2500)", block)
        self.assertNotIn("setStatus(", block)

    def test_offline_bar_hidden_while_waking(self):
        # 起動中はオフライン帯も出さない（保存した会話はそのまま見える）。
        block = function_block("showOfflineBar")
        self.assertIn("data.waking", block)
        self.assertIn('bar.style.display = "none";', block)
        self.assertNotIn("起動後に自動で更新します", block)

    def test_session_list_has_no_offline_tag(self):
        # 一覧・クイック切替の「💤 停止中」は出さない。
        self.assertNotIn('tail.push("💤 停止中")', SOURCE)
        self.assertNotIn('session.offline ? " · 💤 停止中"', SOURCE)

    def test_queued_send_is_not_announced(self):
        # 送信待ちの予告は出さず、通常の送信と同じ表示にする。
        self.assertNotIn("停止中のため送信待ちに入れました", SOURCE)
        self.assertNotIn("showQueuedPrompt", SOURCE)


if __name__ == "__main__":
    unittest.main()
