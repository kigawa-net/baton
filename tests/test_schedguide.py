import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SchedGuideTest(unittest.TestCase):
    def test_empty_state_points_to_reserve_form(self):
        idx = SOURCE.index("function renderSchedules()")
        block = SOURCE[idx:idx + 1200]
        # 空のときは「どこから作るか」を出し、その場で開けるようにする。
        self.assertIn("定期送信はありません", block)
        self.assertIn("送信欄の「🕐 予約」から作成できます", block)
        self.assertIn("🕐 予約フォームを開く", block)
        self.assertIn("openReserveForm();", block)
        self.assertIn("setChatOpen(true);", block)

    def test_target_missing_guide_has_no_removed_search(self):
        # 一覧検索は v0.10.438 で削除済みなので、存在しない検索を案内しない。
        self.assertIn('link.title = target.found ? "このセッションを開く" : "一覧に無いため開けません";', SOURCE)
        self.assertNotIn("検索してください", SOURCE)

    def test_reserve_form_shared(self):
        # 開く処理は openReserveForm に集約し、トグルは開閉だけにする。
        self.assertIn("function openReserveForm()", SOURCE)
        idx = SOURCE.index('$("reserve-toggle").onclick')
        block = SOURCE[idx:idx + 300]
        self.assertIn("openReserveForm();", block)
        self.assertIn('box.style.display = "none";', block)


if __name__ == "__main__":
    unittest.main()
