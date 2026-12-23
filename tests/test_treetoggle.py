"""全プロジェクトの一括開閉（利用統計: project-toggle の連続クリック対策）。"""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- tree toggle (shared, testable) ---"
END = "// --- /tree toggle ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TreeToggleHelperTest(unittest.TestCase):
    def test_helpers(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const groups = [{id: "a"}, {id: "b"}, {id: "__other"}, {id: "d:/x"}];
check("ids", treeGroupIds(groups), ["a", "b"]);
check("ids-null", treeGroupIds(null), []);
check("empty-not-closed", allTreeCollapsed([], {}), false);
check("none-closed", allTreeCollapsed(["a", "b"], {}), false);
check("some-closed", allTreeCollapsed(["a", "b"], {a: true}), false);
check("all-closed", allTreeCollapsed(["a", "b"], {a: true, b: true}), true);
check("close-all", treeToggleNext(["a", "b"], {}), {a: true, b: true});
check("open-all", treeToggleNext(["a", "b"], {a: true, b: true}), {a: false, b: false});
check("close-if-mixed", treeToggleNext(["a", "b"], {a: true, b: false}), {a: true, b: true});
console.log("treetoggle OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("treetoggle OK", result.stdout)


class TreeToggleWiringTest(unittest.TestCase):
    def test_button_in_filter_row(self):
        idx = SOURCE.index('<div class="filter">')
        block = SOURCE[idx:SOURCE.index('<div id="list-status"', idx)]
        self.assertIn('id="tree-toggle"', block)
        self.assertLess(block.index('id="flat"'), block.index('id="tree-toggle"'))
        self.assertIn('title="プロジェクトをすべて折りたたむ／開く"', block)

    def test_wiring_and_label(self):
        self.assertIn('$("tree-toggle").onclick', SOURCE)
        self.assertIn('usageRecordServer("ui:tree-toggle");', SOURCE)
        self.assertIn('"ui:tree-toggle": "全プロジェクト開閉",', SOURCE)
        self.assertIn("function syncTreeToggle()", SOURCE)
        self.assertIn("syncTreeToggle();", SOURCE)
        # フラット表示中はプロジェクト見出しが無いので出さない。
        self.assertIn("btn.hidden = flat || !ids.length;", SOURCE)


if __name__ == "__main__":
    unittest.main()
