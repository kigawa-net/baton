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
        # 行ボタンを渡して、ダブルクリック中は無効化して二重送信を防ぐ（v0.10.536）。
        self.assertIn("toggleArchive(session, arch);", block)
        idx = SOURCE.index("async function toggleArchive(target, button)")
        tblock = SOURCE[idx:SOURCE.index("async function removeSession()", idx)]
        self.assertIn("if (button && button.disabled) return;", tblock)
        self.assertIn("if (button) button.disabled = true;", tblock)
        self.assertIn("finally { if (button) button.disabled = false; }", tblock)

    def test_menu_archive_is_first(self):
        # メニューの「アーカイブ」はメニュー操作の65%（menu 85回中 archive 55回）で
        # 最頻出。先頭に置いて1クリック目で当たるようにする（v0.10.470）。
        i_archive = SOURCE.index('<button id="archive"')
        i_rename = SOURCE.index('<button id="rename"')
        self.assertLess(i_archive, i_rename)

    def test_archived_count_sits_on_existing_filter(self):
        # アーカイブ55回に対し「アーカイブ含む」は7日間0回＝消えた先が分からない。
        # 独立ボタン（v0.10.471）は0回だったので、既存の「アーカイブ含む」に
        # 件数を載せて統合した（デスクトップでは絞り込みが常時表示）。
        self.assertNotIn('id="archived-jump"', SOURCE)
        self.assertIn('<span id="archived-count"></span>', SOURCE)
        idx = SOURCE.index('const archCountEl = $("archived-count");')
        block = SOURCE[idx:idx + 400]
        self.assertIn('.filter((s) => s && s.archived).length;', block)
        self.assertNotIn("ui:archived-badge", SOURCE)

    def test_toggle_takes_target_session(self):
        idx = SOURCE.index("async function toggleArchive(target, button)")
        block = SOURCE[idx:SOURCE.index("async function removeSession()", idx)]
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
        # 常時表示（ホバー時表示の行ボタンは428・430・442と全て0回だったため）。
        self.assertNotIn("opacity:0; z-index:2", SOURCE)  # 非表示指定が消えている
        self.assertIn(".rowact:hover { color:var(--fg); border-color:var(--accent); }", SOURCE)
        # 本文がボタンの下に潜らないよう右に余白（デスクトップ・スマホ）。
        self.assertIn("padding:9px 40px 9px 10px", SOURCE)
        self.assertIn(".rowact { opacity:1; width:36px; min-height:36px; }", SOURCE)
        self.assertIn(".session { padding-right:46px; }", SOURCE)


if __name__ == "__main__":
    unittest.main()
