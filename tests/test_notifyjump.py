import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class NotifyJumpTest(unittest.TestCase):
    def test_notification_click_jumps_to_latest(self):
        self.assertIn("function jumpToLatestLog()", SOURCE)
        idx = SOURCE.index("function sendBackgroundNotification(title, body)")
        # denied の記録（v0.10.479）と ui:notified の記録が入ったので範囲を広げる。
        block = SOURCE[idx:idx + 1400]
        # 初回の許可は通知のタイミングで取る（デフォルトONのため）。
        self.assertIn('if (Notification.permission === "default") {', block)
        # 通知が拒否されていることだけ切り分けて記録する（0回の原因の切り分け）。
        self.assertIn('usageRecord(localStorage, "ui:notify-denied");', block)
        self.assertIn("jumpToLatestLog();", block)
        self.assertIn("window.focus();", block)

    def test_button_uses_same_helper(self):
        idx = SOURCE.index('$("logbottom").onclick')
        block = SOURCE[idx:idx + 300]
        self.assertIn("jumpToLatestLog();", block)
        # ヘルパー側で位置の記憶と追従をそろえる。
        idx = SOURCE.index("function jumpToLatestLog()")
        helper = SOURCE[idx:idx + 500]
        self.assertIn("state.expectTop = log.scrollHeight;", helper)
        self.assertIn("state.jumpToBottom = true;", helper)


if __name__ == "__main__":
    unittest.main()
