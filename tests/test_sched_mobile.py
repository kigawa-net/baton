import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ScheduleMobileTest(unittest.TestCase):
    def test_sidebar_open_switches_to_chat(self):
        # 定期送信の詳細はチャット側（main）に出る。スマホでは一覧から
        # 切り替えないと何も見えないため、選択時に chat-open にする。
        idx = SOURCE.index("button.onclick = () => {")
        # 定期送信一覧のハンドラ（setChatOpen を含む方）を探す。
        at = SOURCE.index("editSchedule(item.id);")
        block = SOURCE[at - 700:at + 200]
        self.assertIn("setChatOpen(true);", block)
        self.assertIn('$("sched-detail")', block)

    def test_sched_detail_lives_in_main(self):
        # 前提の確認: 一覧は aside、詳細は main にある（別ペイン）。
        self.assertLess(SOURCE.index('id="schedbox"'), SOURCE.index('id="mainbox"'))
        self.assertGreater(SOURCE.index('id="sched-detail"'), SOURCE.index('id="mainbox"'))


if __name__ == "__main__":
    unittest.main()
