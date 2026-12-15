import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// いま見ている位置に近い一致から探し始める"
END = "function openFind()"


class FindNearWiringTest(unittest.TestCase):
    def test_open_find_starts_near_view(self):
        self.assertIn("function findPosNearView(hits, box)", SOURCE)
        idx = SOURCE.index("function openFind()")
        block = SOURCE[idx:idx + 800]
        self.assertIn("findState.pos = findPosNearView(hits);", block)
        self.assertIn("moveFind(0);", block)


@unittest.skipUnless(shutil.which("node"), "node is required")
class FindNearRuntimeTest(unittest.TestCase):
    def test_nearest_visible_hit(self):
        helpers = SOURCE[SOURCE.index(START):SOURCE.index(END)]
        script = r'''
global.msgDivKey = (m) => "k" + m.n;
global.state = {lastMessages: [{n: 0}, {n: 1}, {n: 2}]};
const bottoms = {k0: -120, k1: 40, k2: 300};
global.document = {
  querySelector(sel) {
    const key = sel.split('data-mk="')[1].replace('"]', "");
    if (!(key in bottoms)) return null;
    return {getBoundingClientRect: () => ({top: bottoms[key], bottom: bottoms[key]})};
  },
};
global.$ = (id) => ({getBoundingClientRect: () => ({top: 0})});
''' + helpers + r'''
function check(name, cond) {
  if (!cond) { console.error(name + " failed"); process.exit(1); }
}
check("near", findPosNearView([0, 1, 2]) === 1);
check("all-above", findPosNearView([0]) === 0);
check("empty", findPosNearView([]) === 0);
check("null", findPosNearView(null) === 0);
bottoms.k2 = 5;
check("later", findPosNearView([2]) === 0);
bottoms.k2 = 300;
console.log("findnear OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("findnear OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
