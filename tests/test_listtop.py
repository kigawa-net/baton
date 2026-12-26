import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ListTopWiringTest(unittest.TestCase):
    def test_scroll_is_saved_and_restored_before_auto_open(self):
        self.assertIn('const LIST_TOP_KEY = "baton-listtop";', SOURCE)
        self.assertIn('$("sessions").addEventListener("scroll", () => {', SOURCE)
        self.assertIn("saveListTop(state.listScroll);", SOURCE)
        self.assertIn('restoreListTop($("sessions"));', SOURCE)
        idx_restore = SOURCE.index('restoreListTop($("sessions"));')
        idx_auto = SOURCE.index("const autoOpen = shouldAutoOpenSession(explicit, isNarrowScreen());")
        self.assertLess(idx_restore, idx_auto)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ListTopRuntimeTest(unittest.TestCase):
    def test_save_load_restore(self):
        start = SOURCE.index("// 一覧のスクロール位置は")
        end = SOURCE.index("function backToList()", start)
        block = SOURCE[start:end]
        script = r'''
''' + block + r'''
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
const data = {};
const storage = {
  getItem(k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
  setItem(k, v) { data[k] = String(v); },
};
check("load-empty", loadListTop(storage), 0);
saveListTop(345.7, storage);
check("load-saved", loadListTop(storage), 345);
const box = { scrollTop: 0 };
check("restore", restoreListTop(box, storage), 345);
check("box-top", box.scrollTop, 345);
saveListTop(-5, storage);
check("clamp", loadListTop(storage), 0);
saveListTop("bad", storage);
check("bad", loadListTop(storage), 0);
console.log("listtop OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("listtop OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
