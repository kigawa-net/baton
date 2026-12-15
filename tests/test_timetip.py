import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class TimeTipTest(unittest.TestCase):
    def test_session_row_time_has_absolute_tooltip(self):
        # 「3分前」だけでは正確な時刻が分からないため、絶対時刻をツールチップに入れる。
        idx = SOURCE.index("when.textContent = fmtTime(session.updated);")
        self.assertIn('when.title = new Date(session.updated).toLocaleString("ja-JP");', SOURCE[idx:idx + 300])

    def test_quick_switch_row_tooltip(self):
        idx = SOURCE.index("item.onclick = () => chooseQuick(session.id);")
        block = SOURCE[idx - 500:idx]
        self.assertIn('item.title = (session.title || session.id)', block)
        self.assertIn('"\\n最終更新: " + new Date(session.updated).toLocaleString("ja-JP")', block)

    def test_composer_selects_have_labels(self):
        self.assertIn('id="model-sel" title="使うモデル" aria-label="使うモデル"', SOURCE)
        self.assertIn('id="delivery" title="実行中のセッションへの送り方" aria-label="実行中のセッションへの送り方"', SOURCE)


if __name__ == "__main__":
    unittest.main()
