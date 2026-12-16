import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class RunFilterInstrumentationTest(unittest.TestCase):
    def test_toggle_is_measured(self):
        # 実行中フィルタは長い待ち時間のマルチタスクで使われる可能性が高い。
        # 未読フィルタ（ui:unread）と同様に計測して、次回の利用分析に備える。
        idx = SOURCE.index('$("running").addEventListener("change"')
        block = SOURCE[idx:idx + 260]
        self.assertIn("setRunningOnly($(\"running\").checked);", block)
        self.assertIn('usageRecord(localStorage, "ui:run-filter");', block)
        self.assertIn('usageRecordServer("ui:run-filter");', block)

    def test_usage_label(self):
        self.assertIn('"ui:run-filter": "実行中フィルタ"', SOURCE)


if __name__ == "__main__":
    unittest.main()
