import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class TermClearTest(unittest.TestCase):
    def test_clear_button(self):
        self.assertIn('<button id="term-clear" class="secondary" title="表示を消す（シェルは続行します）">クリア</button>', SOURCE)
        idx = SOURCE.index('$("term-clear").onclick')
        block = SOURCE[idx:idx + 500]
        self.assertIn("entry.term.clear();", block)
        # 接続していなくても落ちない。
        self.assertIn("if (!entry || !entry.term) return;", block)
        # 利用統計にも出る。
        self.assertIn('"ui:term-clear": "ターミナル表示クリア"', SOURCE)


if __name__ == "__main__":
    unittest.main()
