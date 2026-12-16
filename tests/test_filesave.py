import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FileSaveStateTest(unittest.TestCase):
    def test_save_button_reflects_dirty(self):
        # 保存するものが無いときは押せない（押しても何も起きない状態を見せない）。
        self.assertIn('<button id="file-save" class="secondary" disabled title="未保存の変更はありません">保存</button>', SOURCE)
        self.assertIn("function syncFileSave()", SOURCE)
        idx = SOURCE.index("function syncFileSave()")
        block = SOURCE[idx:idx + 700]
        self.assertIn("btn.disabled = !can;", block)
        self.assertIn("const can = !!fileUI.file && !!fileUI.dirty && !previewing;", block)

    def test_delete_resets_buttons(self):
        idx = SOURCE.index("async function deleteFile()")
        block = SOURCE[idx:idx + 900]
        self.assertIn("fileUI.dirty = false;", block)
        self.assertIn("syncFileSave();", block)
        self.assertIn("syncFilePreviewButton();", block)

    def test_sync_called_on_edit_open_save(self):
        idx = SOURCE.index('$("filetext").addEventListener("input"')
        self.assertIn("syncFileSave();", SOURCE[idx:idx + 300])
        idx = SOURCE.index("async function saveFile()")
        self.assertIn("syncFileSave();", SOURCE[idx:idx + 900])

    def test_save_without_changes_does_not_write(self):
        idx = SOURCE.index("async function saveFile()")
        block = SOURCE[idx:idx + 900]
        self.assertIn('fileStatus("未保存の変更はありません");', block)
        # 書き込みの前に抜ける（順序も確認する）。
        self.assertLess(block.index("未保存の変更はありません"), block.index('api("/file"'))


if __name__ == "__main__":
    unittest.main()
