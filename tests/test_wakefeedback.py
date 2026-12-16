import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class WakeFeedbackTest(unittest.TestCase):
    def test_wake_reports_progress_and_usage(self):
        # 起動は数十秒かかることがあるため、ステータスで状態を出す。
        # 併せてサーバー側にも使用を記録する（これまでは端末内だけだった）。
        idx = SOURCE.index('$("offline-wake").onclick')
        block = SOURCE[idx:idx + 500]
        self.assertIn('usageRecordServer("ui:session-wake");', block)
        self.assertIn("pod を起動しています…", block)
        self.assertIn("setOfflineWaking(true);", block)


if __name__ == "__main__":
    unittest.main()
