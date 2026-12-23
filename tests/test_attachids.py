"""添付欄の id が1つだけであること（重複すると getElementById が先勝ちで死ぬ）。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class AttachIdTest(unittest.TestCase):
    def test_files_id_is_unique(self):
        # id="files" はコンポーパの添付 textarea だけが持つ。ヘッダの「ファイル」
        # ボタンが同じ id を持つと textarea が完全に無視され、手入力の添付が
        # 一切送られない（＝別の画像を読まれる）原因になる。
        self.assertEqual(SOURCE.count('id="files"'), 1)
        self.assertIn('<textarea id="files"', SOURCE)

    def test_file_browser_button_has_own_id(self):
        self.assertIn('<button id="filebtn"', SOURCE)
        self.assertEqual(SOURCE.count('id="filebtn"'), 1)
        self.assertIn('$("filebtn").onclick = toggleFiles;', SOURCE)
        # usage の id ループとラベルもボタン側に合わせる。
        self.assertIn('"filebtn", "notify", "settings", "remove",', SOURCE)
        self.assertIn('"ui:filebtn": "ファイル",', SOURCE)

    def test_file_button_lives_in_more_menu(self):
        # ヘッダー常時表示で0回/10日だったため ︙ メニューへ移動（v0.10.517）。
        start = SOURCE.index('<details id="moremenu"')
        menu = SOURCE[start:SOURCE.index('</details>', start)]
        self.assertIn('id="filebtn"', menu)
        header = SOURCE[SOURCE.index('<header>'):start]
        self.assertNotIn('id="filebtn"', header)

    def test_no_duplicate_ids_in_markup(self):
        ids = [i for i in re.findall(r'\bid="([^"]+)"', SOURCE) if "${" not in i]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(dupes, [], "HTML の id が重複している: " + ", ".join(dupes))

    def test_session_switch_clears_attachments(self):
        # 添付はセッションごとに保存していないので、切り替えたら消す。
        idx = SOURCE.index("async function selectSession(id, opts)")
        block = SOURCE[idx:idx + 6000]
        self.assertIn('$("files").value = "";', block)
        self.assertIn('$("urls").value = "";', block)
        self.assertIn('$("clip").checked = false;', block)

    def test_retry_sends_attachments_with_text(self):
        # 再送は本文だけ持ち帰り、添付を落とさない。
        idx = SOURCE.index("async function retryLastPrompt")
        block = SOURCE[idx:idx + 3000]
        self.assertIn('files: lines($("files").value)', block)
        self.assertIn('urls: lines($("urls").value)', block)


if __name__ == "__main__":
    unittest.main()
