import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FileReloadTest(unittest.TestCase):
    def test_reload_refreshes_open_file(self):
        # AI が書き換えたファイルを、再読込でそのまま確認できるようにする。
        self.assertIn('title="ツリーと、いま開いているファイル（未保存でなければ）を再読込">再読込</button>', SOURCE)
        idx = SOURCE.index('$("file-reload").onclick')
        block = SOURCE[idx:idx + 700]
        self.assertIn("const open = fileUI.file;", block)
        self.assertIn("await openFile(open);", block)
        self.assertIn("await renderFileTree();", block)
        # 未保存のときは内容を上書きしない。
        self.assertIn("if (open && fileUI.dirty) {", block)
        self.assertIn("開いているファイルは再読込しません", block)


if __name__ == "__main__":
    unittest.main()
