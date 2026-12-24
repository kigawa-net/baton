import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class StickyHeadersTest(unittest.TestCase):
    def test_header_wrapped_per_project_and_sticky(self):
        # 一覧のスクロール中もプロジェクト名を見失わないよう、見出しを上端に固定する
        # （v0.10.533。session-select 3499回・project-toggle 269回・flat 305回）。
        idx = SOURCE.index(".treenode {")
        css = SOURCE[idx:SOURCE.index("\n", idx)]
        self.assertIn("position:sticky;", css)
        self.assertIn("top:0;", css)
        self.assertIn("background:var(--panel);", css)

        idx = SOURCE.index("for (const group of groups) {")
        end = SOURCE.index("document.title = composeTitle", idx)
        block = SOURCE[idx:end]
        self.assertIn('groupBox.className = "treegroup";', block)
        self.assertIn("groupBox.appendChild(header);", block)
        self.assertIn("box.appendChild(groupBox);", block)
        self.assertIn("groupBox.appendChild(kids);", block)
        self.assertNotIn("box.appendChild(header);", block)
        self.assertNotIn("box.appendChild(kids);", block)

    def test_scroll_anchor_skips_sticky_project_header(self):
        # sticky な見出しは常に上端にいるため、スクロール位置の基準はセッション行にする
        # （v0.10.539。見出しを基準にすると再描画で上の高さが変わっても補正できない）。
        idx = SOURCE.index("function listAnchor(box)")
        block = SOURCE[idx:SOURCE.index("function applyListAnchor", idx)]
        self.assertIn("""querySelectorAll('[data-key^="s:"]')""", block)
        self.assertNotIn('querySelectorAll("[data-key]")', block)


if __name__ == "__main__":
    unittest.main()
