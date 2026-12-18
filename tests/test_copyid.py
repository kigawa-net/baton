import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class CopyIdTest(unittest.TestCase):
    def test_menu_button(self):
        # スクリプトやリンクに使うセッションIDをメニューからコピーできる。
        self.assertIn('id="copyid" class="secondary" disabled', SOURCE)
        self.assertIn('"rename", "move", "archive", "copyid"', SOURCE)
        self.assertIn('$("copyid").onclick', SOURCE)
        self.assertIn("copyMessage(state.current.id, null);", SOURCE)
        self.assertIn('"ui:copy-id"', SOURCE)


if __name__ == "__main__":
    unittest.main()
