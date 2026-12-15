import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FileNewSessionTest(unittest.TestCase):
    def test_button_creates_session_in_current_dir(self):
        self.assertIn('<button id="file-new-session" class="secondary" title="いまのディレクトリで新しいセッションを作成">＋ セッション</button>', SOURCE)
        idx = SOURCE.index('$("file-new-session").onclick')
        block = SOURCE[idx:idx + 500]
        # パス欄 → パネルの起点 の順に使い、無ければセッションのディレクトリ。
        self.assertIn('const dir = moveNormalize($("file-jump").value) || fileUI.root || "";', block)
        self.assertIn("openCreateModal(dir);", block)
        # 作成ダイアログの裏にファイルパネルが残らないようにする。
        self.assertIn("closeFiles();", block)
        self.assertIn('usageRecord(localStorage, "ui:session-create");', block)


if __name__ == "__main__":
    unittest.main()
