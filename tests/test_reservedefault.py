import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ReserveDefaultTest(unittest.TestCase):
    def test_target_defaults_to_new_without_session(self):
        idx = SOURCE.index('$("reserve-toggle").onclick')
        block = SOURCE[idx:idx + 900]
        self.assertIn('if (show && !state.current) $("reserve-target").value = "new";', block)
        # 開くたびに前回のエラー表示を消す。
        self.assertIn('if (show) reserveStatus("");', block)


if __name__ == "__main__":
    unittest.main()
