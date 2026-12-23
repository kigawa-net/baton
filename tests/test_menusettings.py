"""︙メニューの並び: 利用統計で多い項目を先に置く。"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class MenuOrderTest(unittest.TestCase):
    def test_settings_first_in_tools_group(self):
        # 10日間のメニュー直後の遷移: archive 73, settings 27,
        # file 0, notify 0。設定は「表示・ツール」の先頭に置く。
        i_group = SOURCE.index('<div class="menusec">表示・ツール</div>')
        i_settings = SOURCE.index('<button id="settings"', i_group)
        i_file = SOURCE.index('<button id="filebtn"', i_group)
        i_notify = SOURCE.index('<button id="notify"', i_group)
        self.assertLess(i_settings, i_file)
        self.assertLess(i_settings, i_notify)
        # セッション区分の先頭はアーカイブのまま。
        i_session = SOURCE.index('<div class="menusec">セッション</div>')
        i_archive = SOURCE.index('<button id="archive"', i_session)
        i_rename = SOURCE.index('<button id="rename"', i_session)
        self.assertLess(i_archive, i_rename)


if __name__ == "__main__":
    unittest.main()
