import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class LabelClarityTest(unittest.TestCase):
    def test_inbox_label(self):
        # 「待機」だけでは何の一覧か分かりにくいため「送信待ち」にする。
        self.assertIn('title="送信待ちの一覧">送信待ち</button>', SOURCE)
        self.assertIn('$("inbox").textContent = "送信待ち" + (state.inboxCount ? " (" + state.inboxCount + ")" : "");', SOURCE)

    def test_files_button_title(self):
        # ファイルパネルは既定ディレクトリではなく、セッションのディレクトリを開く。
        self.assertIn('title="このセッションのディレクトリのファイルを編集（未選択時は既定ディレクトリ）">ファイル</button>', SOURCE)


if __name__ == "__main__":
    unittest.main()
