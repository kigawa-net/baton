import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class PolishTest(unittest.TestCase):
    def test_health_click_refresh(self):
        self.assertIn('$("health").onclick = () => { loadHealth(); loadUsageBadge(); };', SOURCE)
        self.assertIn("（クリックで再確認）", SOURCE)
        self.assertIn("#health { cursor:pointer; }", SOURCE)
        # キーボードでも再確認できる。
        self.assertIn('id="health" class="muted" role="button" tabindex="0"', SOURCE)
        self.assertIn('$("health").addEventListener("keydown"', SOURCE)

    def test_dialog_focus(self):
        idx = SOURCE.index("async function openMoveDialog")
        block = SOURCE[idx:idx + 1400]
        self.assertIn("select.focus();", block)
        idx = SOURCE.index("async function openModelDialog")
        block = SOURCE[idx:idx + 1400]
        self.assertIn('$("model-select").focus();', block)

    def test_title_dblclick_rename(self):
        self.assertIn('$("title").ondblclick = () => { if (state.current) renameSession(); };', SOURCE)
        self.assertIn("（ダブルクリックで名前変更）", SOURCE)


if __name__ == "__main__":
    unittest.main()
