import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class RowArchiveWiringTest(unittest.TestCase):
    def test_row_button_created(self):
        # アーカイブは︙メニュー経由が最多（メニュー直後15秒の69%、12/13〜12/20 の
        # 利用統計）なので、一覧の行に1クリックのボタンを出す。
        self.assertIn('arch.className = "rowact";', SOURCE)
        self.assertIn('arch.textContent = session.archived ? "↩" : "🗂";', SOURCE)
        self.assertIn("復元して一覧に戻す", SOURCE)
        self.assertIn("アーカイブして一覧から隠す", SOURCE)
        self.assertIn('arch.setAttribute("aria-label",', SOURCE)

    def test_row_button_does_not_open_row(self):
        # 行を押したときの「開く」とは分ける（開くは行の本体クリック）。
        idx = SOURCE.index("arch.onclick = (event) => {")
        block = SOURCE[idx:idx + 400]
        self.assertIn("event.preventDefault();", block)
        self.assertIn("event.stopPropagation();", block)
        # 効果測定のため、メニューの archive と別のキーで数える。
        self.assertIn('usageRecord(localStorage, "ui:row-archive");', block)
        self.assertIn('"ui:row-archive": "行のアーカイブ",', SOURCE)
        self.assertIn("toggleArchive(session);", block)

    def test_toggle_takes_target_session(self):
        idx = SOURCE.index("async function toggleArchive(target)")
        block = SOURCE[idx:idx + 1800]
        # 行のボタンで別のセッションをアーカイブしても、いま開いているものを
        # 勝手に切り替えない（対象がいま開いているセッションのときだけ次を開く）。
        self.assertIn("const wasCurrent = !!(state.current && state.current.id === id);", block)
        self.assertIn("if (!wasCurrent) return;", block)
        self.assertIn("pickNextAfterArchive(all, id, dir)", block)
        self.assertIn("await selectSession(next.id);", block)
        # メニューのボタンはイベントを渡さない（誤って引数にしない）。
        self.assertIn('$("archive").onclick = () => toggleArchive();', SOURCE)

    def test_css(self):
        self.assertIn(".sessionrow { position:relative; }", SOURCE)
        # デスクホバー/フォーカス時だけ出し、スマホは常時表示＋本文の右に余白。
        self.assertIn(".sessionrow:hover .rowact, .sessionrow:focus-within .rowact, .rowact:focus-visible { opacity:1; }", SOURCE)
        self.assertIn(".rowact { opacity:1; width:36px; min-height:36px; }", SOURCE)
        self.assertIn(".session { padding-right:46px; }", SOURCE)


if __name__ == "__main__":
    unittest.main()
