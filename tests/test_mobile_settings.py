"""スマホの一覧画面から設定を開けること。

スマホ幅（760px以下）では main（チャット側のヘッダーと ︙ メニュー）が
display:none になるため、aside 側にも設定を開く入口が要る（v0.10.560）。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class MobileSettingsEntryTest(unittest.TestCase):
    def test_settings_button_in_sidebar_brand(self):
        aside_start = SOURCE.index("<aside>")
        aside_end = SOURCE.index("</aside>")
        main_start = SOURCE.index("<main id=\"mainbox\">")
        button = SOURCE.index('id="sidebar-settings"', aside_start)
        self.assertLess(button, aside_end)
        self.assertLess(aside_end, main_start)

    def test_sidebar_settings_opens_config(self):
        self.assertIn('$("sidebar-settings").onclick = () => openConfig();', SOURCE)

    def test_sidebar_settings_compact_on_mobile(self):
        # ブランド行の高さを保ちつつ、タップできる大きさにする。
        self.assertIn(".brand-settings { width:auto; min-height:30px;", SOURCE)
        # スマホ幅でも aside を表示する（一覧画面）。
        self.assertIn("body:not(.chat-open) aside { height:100vh; height:var(--app-height, 100dvh); }", SOURCE)


if __name__ == "__main__":
    unittest.main()
