import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FileEditorUxTest(unittest.TestCase):
    def test_dirty_tracking(self):
        # 編集したら未保存を示す。保存で解除する。
        self.assertIn("forceEdit: false, dirty: false }", SOURCE)
        self.assertIn("fileUI.dirty = true;", SOURCE)
        self.assertIn("fileUI.dirty = false;", SOURCE)
        self.assertIn("未保存の変更があります（Ctrl/⌘+S で保存）", SOURCE)

    def test_ctrl_s_saves(self):
        idx = SOURCE.index('String(event.key).toLowerCase() === "s"')
        block = SOURCE[idx:idx + 400]
        self.assertIn('$("filebox")', block)
        self.assertIn("saveFile();", block)

    def test_discard_confirm(self):
        # 未保存のまま別ファイルを開くときは確認する。
        self.assertIn("破棄して別のファイルを開きますか？", SOURCE)


if __name__ == "__main__":
    unittest.main()
