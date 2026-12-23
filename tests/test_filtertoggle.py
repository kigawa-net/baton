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
check("flat-not-counted", filterActiveCount({ flat: true }), 0);
check("hide-running", filterActiveCount({ "hide-running": true }), 1);
check("all", filterActiveCount({ archived: true, flat: true, running: true, "hide-running": true, unread: true }), 4);
check("label-none", filterToggleLabel(0), "絞り込み");
check("label-two", filterToggleLabel(2), "絞り込み (2)");
console.log("filtertoggle OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("filtertoggle OK", result.stdout)


class FilterToggleLayoutTest(unittest.TestCase):
    def test_dom_structure(self):
        # 常時使うフラットだけ外に出し、残りは #filter-opts に折りたたむ（v0.10.516）。
        idx = SOURCE.index('<div class="filter">')
        block = SOURCE[idx:SOURCE.index('<div id="list-status"', idx)]
        self.assertIn('id="filter-toggle"', block)
        self.assertIn('aria-controls="filter-opts"', block)
        self.assertIn('aria-expanded="false"', block)
        opt_at = block.index('id="filter-opts"')
        self.assertLess(block.index('id="flat"'), opt_at)
        self.assertLess(block.index('id="archived"', opt_at), block.index('id="unread"', opt_at))
        # 件数表示は折りたたまれた領域の外（開かなくても件数が見える）。
        self.assertGreater(opt_at, block.index('id="filter-count"'))

    def test_css(self):
        self.assertIn("#filter-opts { display:none; flex:1 1 100%; flex-wrap:wrap; gap:8px; align-items:center; }", SOURCE)
        self.assertIn("#filter-opts.open { display:flex; }", SOURCE)
        self.assertIn("#filter-toggle { display:inline-block; flex:none; }", SOURCE)
        self.assertIn("#filter-toggle.on { color:var(--accent); border-color:var(--accent); font-weight:600; }", SOURCE)
        self.assertIn("#filter-toggle { display:inline-block; min-height:36px; }", SOURCE)

    def test_wiring(self):
        self.assertIn('$("filter-toggle").onclick', SOURCE)
        self.assertIn('function syncFilterToggle()', SOURCE)
        self.assertIn('syncFilterToggle();', SOURCE)
        # 初期化時にも（URL 引数などでチェックが変わった後に）合わせる。
        idx = SOURCE.index('checked = isArchivedView();')
        self.assertIn("syncFilterToggle();", SOURCE[idx:idx + 200])
        self.assertIn('"ui:filter-toggle": "絞り込み開閉"', SOURCE)



if __name__ == "__main__":
    unittest.main()
