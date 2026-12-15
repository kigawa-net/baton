import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FindWarnTest(unittest.TestCase):
    def test_warn_class_and_live_region(self):
        # 0件のときは警告色にする（スクリーンリーダーにも件数を通知する）。
        self.assertIn('<span id="find-count" class="muted" aria-live="polite"></span>', SOURCE)
        self.assertIn("#findbar #find-count.warn { color:var(--danger); font-weight:600; }", SOURCE)
        self.assertIn("function updateFindCount(hits, hasQuery)", SOURCE)
        self.assertIn('el.classList.toggle("warn", !!hasQuery && !hits.length);', SOURCE)
        # 移動先が無いときは ↑↓ を無効にする（押しても何も起きない状態を見せない）。
        self.assertIn('for (const id of ["find-prev", "find-next"]) {', SOURCE)
        self.assertIn("btn.disabled = hits.length < 2;", SOURCE)
        # 件数の更新はすべて共通関数を通す（片方だけ古い表示が残らないように）。
        self.assertIn("updateFindCount(hits, !!$(\"find-input\").value.trim());", SOURCE)
        self.assertIn("updateFindCount(hits, true);", SOURCE)
        self.assertNotIn('$("find-count").textContent = findCountText(', SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class FindWarnRuntimeTest(unittest.TestCase):
    def test_zero_hits_marks_warning(self):
        start = "function findCountText("
        end = "function ensureMessageRendered("
        helpers = SOURCE[SOURCE.index(start):SOURCE.index(end)]
        script = helpers + r'''
const classes = new Set();
const el = {
  textContent: "",
  classList: {
    toggle(name, on) { if (on) classes.add(name); else classes.delete(name); },
    contains(name) { return classes.has(name); },
  },
};
const $ = () => el;
const findState = {pos: 0, open: true};
function check(name, cond) {
  if (!cond) { console.error(name + " failed"); process.exit(1); }
}
updateFindCount([], "");
check("no query -> no warn", el.textContent === "" && !el.classList.contains("warn"));
updateFindCount([], true);
check("zero hits -> warn", el.textContent === "0件" && el.classList.contains("warn"));
check("zero hits -> nav disabled", el.disabled === true);
updateFindCount([3], true);
check("hit -> warn cleared", el.textContent === "1/1件" && !el.classList.contains("warn"));
check("single hit -> nav disabled", el.disabled === true);
updateFindCount([3, 5], true);
check("two hits -> nav enabled", el.disabled === false);
console.log("findwarn OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("findwarn OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
