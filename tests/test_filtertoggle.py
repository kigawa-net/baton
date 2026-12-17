import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- filter toggle (shared, testable) ---"
END = "// --- /filter toggle ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class FilterToggleHelperTest(unittest.TestCase):
    def test_helpers(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("none", filterActiveCount({}), 0);
check("null", filterActiveCount(null), 0);
check("one", filterActiveCount({ unread: true }), 1);
check("two", filterActiveCount({ archived: true, running: true, unread: false }), 2);
check("all", filterActiveCount({ archived: true, flat: true, running: true, unread: true }), 4);
check("label-none", filterToggleLabel(0), "絞り込み");
check("label-two", filterToggleLabel(2), "絞り込み (2)");
console.log("filtertoggle OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("filtertoggle OK", result.stdout)


class FilterToggleLayoutTest(unittest.TestCase):
    def test_dom_structure(self):
        # 広い画面では display:contents で透過し、スマホでは折りたたむ。
        # チェック4種とすべて既読は #filter-opts の中に移した（件数表示は外）。
        idx = SOURCE.index('<div class="filter">')
        block = SOURCE[idx:SOURCE.index('<div id="list-status"', idx)]
        self.assertIn('id="filter-toggle"', block)
        self.assertIn('aria-controls="filter-opts"', block)
        self.assertIn('aria-expanded="false"', block)
        opt_at = block.index('id="filter-opts"')
        self.assertLess(block.index('id="archived"', opt_at), block.index('id="mark-read"'))
        # 件数表示は折りたたまれた領域の外（開かなくても件数が見える）。
        self.assertGreater(opt_at, block.index('id="filter-count"'))

    def test_css(self):
        self.assertIn("#filter-opts { display:contents; }", SOURCE)
        self.assertIn("#filter-toggle { display:none; flex:none; }", SOURCE)
        self.assertIn("#filter-toggle.on { color:var(--accent); border-color:var(--accent); font-weight:600; }", SOURCE)
        # スマホ幅では折りたたみ、開いたときだけ縦に並べる。
        self.assertIn("#filter-toggle { display:inline-block; min-height:36px; }", SOURCE)
        self.assertIn("#filter-opts { display:none; flex:1 1 100%; flex-wrap:wrap; gap:8px; align-items:center; }", SOURCE)
        self.assertIn("#filter-opts.open { display:flex; }", SOURCE)

    def test_wiring(self):
        self.assertIn('$("filter-toggle").onclick', SOURCE)
        self.assertIn('function syncFilterToggle()', SOURCE)
        self.assertIn('syncFilterToggle();', SOURCE)
        # 初期化時にも（URL 引数などでチェックが変わった後に）合わせる。
        idx = SOURCE.index('checked = isArchivedView();')
        self.assertIn("syncFilterToggle();", SOURCE[idx:idx + 200])
        self.assertIn('"ui:filter-toggle": "絞り込み開閉"', SOURCE)


class RowActionsSpaceTest(unittest.TestCase):
    def test_row_buttons_do_not_overlap_title(self):
        # 行の [マージ][進め][↔] はタッチ端末では常時表示。
        # 本文の右余白が従来の 40px のままだと、開こうとしたタップで
        # 「進めて / マージ」を誤送信するため、ボタンがある行は余白を空ける。
        self.assertIn(".sessionrow.has-actions .session { padding-right:144px; }", SOURCE)
        idx = SOURCE.index('row.classList.add("has-actions")')
        block = SOURCE[idx - 400:idx + 400]
        self.assertIn('!flags.active && !flags.pending', block)
        self.assertIn('mgBtn.className = "sessionmerge secondary"', SOURCE[idx:idx + 2000])


if __name__ == "__main__":
    unittest.main()
