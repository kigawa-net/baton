import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class DeliverySelectRemovalTest(unittest.TestCase):
    def test_removed(self):
        # 送信欄の送り方（自動/キュー/割り込む）は ui:delivery 0回/10日だったため削除（v0.10.515）。
        # 実行中のセッションへの送信は既定でキュー（API/MCP など delivery 省略時も v0.10.546 から queue）。
        # 割り込みは API/MCP・予約・再送で delivery="steer" を明示したときだけ。
        self.assertNotIn('id="delivery"', SOURCE)
        self.assertNotIn("loadDeliveryPref", SOURCE)
        self.assertNotIn("saveDeliveryPref", SOURCE)
        self.assertNotIn("baton-delivery", SOURCE)
        self.assertNotIn("ui:delivery", SOURCE)
        self.assertIn('if (state.current.active) payload.delivery = "queue";', SOURCE)
        self.assertIn('id="inbox-resend-mode"', SOURCE)


if __name__ == "__main__":
    unittest.main()
