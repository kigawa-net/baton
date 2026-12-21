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

    def test_toggle_asks_permission_first(self):
        # 既定は ON（v0.10.468）だが permission が default のままだと、1回押すと
        # 「オフになる」だけで許可ダイアログに到達できなかった。
        # ui:notify / ui:notified が利用統計で0回だった原因（v0.10.484）。
        idx = SOURCE.index("async function toggleNotify()")
        block = SOURCE[idx:idx + 1600]
        default_at = block.index('if (Notification.permission === "default") {')
        enabled_at = block.index("if (notifyEnabled()) {")
        self.assertLess(default_at, enabled_at, "未許可なら先に requestPermission を呼ぶ")
        self.assertIn("await Notification.requestPermission();", block)
        # 許可できたら既定 ON のまま確定する（ON/OFF の切り替えに戻さない）。
        self.assertIn('localStorage.removeItem("baton-notify");', block[default_at:enabled_at])

    def test_boot_records_permission_state(self):
        # 起動時に未許可(default)だけ記録し、通知0回の原因を数字で切り分ける。
        idx = SOURCE.index("await safe(async () => { syncNotifyButton(); });")
        block = SOURCE[idx:idx + 600]
        self.assertIn('usageRecord(localStorage, "ui:notify-pending");', block)
        self.assertIn('usageRecordServer("ui:notify-pending");', block)
        # denied は送信時の ui:notify-denied と重複させない。
        self.assertNotIn("ui:notify-denied", block)

    def test_visible_status_when_tab_shown(self):
        # 通知は document.hidden のときだけ出るため、見ている間に実行が終わっても
        # 画面で気づけなかった（ui:notified が0回の原因の一つ）。画面にも出す。
        idx = SOURCE.index("function notifyCheck(data)")
        # 質問と実行完了の2箇所を両方見るため十分な長さを取る。
        block = SOURCE[idx:idx + 1600]
        self.assertIn('if (document.hidden !== true) setStatus("質問があります: " + name);', block)
        self.assertIn('if (document.hidden !== true) setStatus("実行が終わりました: " + name);', block)
        self.assertIn('if (document.hidden !== true) setStatus("質問があります: " + name);', block)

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
