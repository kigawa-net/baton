import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class AriaLabelsTest(unittest.TestCase):
    def test_icon_buttons_named(self):
        # 記号だけのボタンは読み上げ用の名前を持たせる。
        self.assertIn('id="find-open" class="secondary" title="会話内を検索" aria-label="会話内を検索"', SOURCE)
        self.assertIn('id="keys-open" class="secondary" title="キーボードショートカット（?）" aria-label="キーボードショートカット一覧"', SOURCE)
        self.assertIn('id="find-prev" class="secondary" title="前の一致" aria-label="前の一致"', SOURCE)
        self.assertIn('id="find-next" class="secondary" title="次の一致" aria-label="次の一致"', SOURCE)
        self.assertIn('id="find-close" class="secondary" title="閉じる" aria-label="会話内検索を閉じる"', SOURCE)

    def test_count_announced(self):
        # 件数はスクリーンリーダーにも伝わるようにする。
        self.assertIn('id="filter-count" class="muted" title="表示件数" role="status" aria-live="polite"', SOURCE)


if __name__ == "__main__":
    unittest.main()
