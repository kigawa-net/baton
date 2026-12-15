import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ModelPinLabelTest(unittest.TestCase):
    def test_label_clear(self):
        # 「既定」だけでは何の既定か分からないため動詞まで書く。
        self.assertIn('id="model-pin" class="secondary" title="選んだモデルを新規セッションの既定にする">既定にする</button>', SOURCE)


if __name__ == "__main__":
    unittest.main()
