import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class TimeTipTest(unittest.TestCase):
    def test_session_row_time_has_absolute_tooltip(self):
        # 「3分前」だけでは正確な時刻が分からないため、絶対時刻をツールチップに入れる。
        idx = SOURCE.index("when.textContent = fmtTime(session.updated);")
        self.assertIn('when.title = new Date(session.updated).toLocaleString("ja-JP");', SOURCE[idx:idx + 300])

    def test_composer_selects_have_labels(self):
        self.assertIn('id="model-sel" title="使うモデル" aria-label="使うモデル"', SOURCE)
        # 送り方の選択は10日間0回のため v0.10.515 で削除（実行中は既定でキュー）。
        self.assertNotIn('id="delivery"', SOURCE)


if __name__ == "__main__":
    unittest.main()
