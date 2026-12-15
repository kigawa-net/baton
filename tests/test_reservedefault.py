import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ReserveDefaultTest(unittest.TestCase):
    def test_target_defaults_to_new_without_session(self):
        idx = SOURCE.index("function openReserveForm()")
        block = SOURCE[idx:idx + 900]
        self.assertIn('if (!state.current) $("reserve-target").value = "new";', block)
        # トグルは開く／閉じるだけ（開く処理は openReserveForm に集約）。
        idx = SOURCE.index('$("reserve-toggle").onclick')
        self.assertIn("openReserveForm();", SOURCE[idx:idx + 300])
        # 開くたびに前回のエラー表示を消す。
        self.assertIn('reserveStatus("");', block)


if __name__ == "__main__":
    unittest.main()
