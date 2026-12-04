import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class MoveTargetOptionsTest(unittest.TestCase):
    def test_current_first_deduped_custom_last(self):
        script = extract("moveTargetOptions") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const projects = [
  { id: "a", name: "Alpha", directory: "/work/alpha" },
  { id: "b", name: "", directory: "/work/beta" },
  { id: "a2", name: "Alpha2", directory: "/work/alpha" },
  { id: "c", name: "NoDir", directory: "" },
  { id: "d", name: "Gamma", directory: "/work/gamma" },
];
const r = moveTargetOptions({ directory: "/work/beta" }, projects);
check("current", r.current, "/work/beta");
check("options", r.options, [
  { value: "/work/beta", label: "（現在）/work/beta" },
  { value: "/work/alpha", label: "Alpha — /work/alpha" },
  { value: "/work/gamma", label: "Gamma — /work/gamma" },
  { value: "__custom__", label: "その他（パスを入力…）" },
]);

const r2 = moveTargetOptions({}, []);
check("empty", r2.options, [
  { value: "__custom__", label: "その他（パスを入力…）" },
]);
check("empty-current", r2.current, "");

const r3 = moveTargetOptions({ directory: "/only/current" }, []);
check("only-current", r3.options, [
  { value: "/only/current", label: "（現在）/only/current" },
  { value: "__custom__", label: "その他（パスを入力…）" },
]);
console.log("movepick OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("movepick OK", result.stdout)


class SidebarMoveWiringTest(unittest.TestCase):
    def test_session_row_has_move_button_and_source(self):
        self.assertIn("sessionmove secondary", SOURCE)
        self.assertIn("openMoveDialog(session)", SOURCE)
        self.assertIn("const session = moveSource || state.current;", SOURCE)
        self.assertIn("const session = (source && source.id) ? source : state.current;", SOURCE)


if __name__ == "__main__":
    unittest.main()
