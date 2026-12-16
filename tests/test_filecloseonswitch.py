import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FileCloseOnSwitchTest(unittest.TestCase):
    def test_panel_closes_when_session_changes(self):
        # ファイルパネルはセッションのディレクトリ基準なので、切り替え時に閉じる。
        idx = SOURCE.index("async function selectSession(id, opts)")
        block = SOURCE[idx:idx + 2200]
        self.assertIn('if (changed && $("filebox").style.display !== "none") {', block)
        self.assertIn("未保存の変更を破棄してセッションを切り替えますか？", block)
        self.assertIn("closeFiles({focus: false});", block)

    def test_close_files_can_skip_focus(self):
        idx = SOURCE.index("function closeFiles(opts)")
        block = SOURCE[idx:idx + 400]
        self.assertIn("if (!opts || opts.focus !== false) focusComposer();", block)


if __name__ == "__main__":
    unittest.main()
