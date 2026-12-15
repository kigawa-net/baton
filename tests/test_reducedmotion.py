import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ReducedMotionTest(unittest.TestCase):
    def test_prefers_reduced_motion(self):
        # 動きを減らす設定ではアニメーションと滑らかなスクロールを止める。
        self.assertIn("@media (prefers-reduced-motion: reduce) {", SOURCE)
        self.assertIn("scroll-behavior:auto !important;", SOURCE)
        # 最下部へ移動するときも設定を見る。
        idx = SOURCE.index("function jumpToLatestLog()")
        block = SOURCE[idx:idx + 600]
        self.assertIn('window.matchMedia("(prefers-reduced-motion: reduce)").matches', block)
        self.assertIn('behavior: smooth ? "smooth" : "auto"', block)


if __name__ == "__main__":
    unittest.main()
