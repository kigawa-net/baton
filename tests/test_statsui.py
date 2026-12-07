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
class QuickFilterTest(unittest.TestCase):
    def test_filter_sort_limit(self):
        script = extract("quickFilter") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const sessions = [
  { id: "s1", title: "Baton UI", directory: "/dev/baton", updated: 100 },
  { id: "s2", title: "Infra", directory: "/dev/infra", updated: 300 },
  { id: "s3", title: "Baton docs", directory: "/dev/site", updated: 200 },
];
check("all-sorted", quickFilter(sessions, "", 10).map((s) => s.id), ["s2", "s3", "s1"]);
check("title", quickFilter(sessions, "baton", 10).map((s) => s.id), ["s3", "s1"]);
check("path", quickFilter(sessions, "/dev/infra", 10).map((s) => s.id), ["s2"]);
check("multi-term", quickFilter(sessions, "baton ui", 10).map((s) => s.id), ["s1"]);
check("limit", quickFilter(sessions, "", 2).map((s) => s.id), ["s2", "s3"]);
check("no-match", quickFilter(sessions, "zzz", 10).map((s) => s.id), []);
check("empty", quickFilter(null, "", 10), []);
console.log("quickfilter OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("quickfilter OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class UsagePercentTest(unittest.TestCase):
    def test_percent(self):
        script = extract("usagePercent") + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("half", usagePercent(25, 50), 50);
check("round", usagePercent(1, 3), 33);
check("zero-total", usagePercent(5, 0), 0);
check("negative-total", usagePercent(5, -1), 0);
console.log("usagepercent OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("usagepercent OK", result.stdout)


class StatsUiWiringTest(unittest.TestCase):
    def test_elements_present(self):
        for marker in ('id="quick-open"', 'id="quick-dialog"', 'id="quick-input"',
                       'id="quick-list"', 'id="collapse-all"', 'id="expand-all"',
                       'id="search"', 'kbMoveIndex', 'paintKbActive',
                       'moveKbSelection', 'activateKbSelection', 'ui:listkey',
                       '.sessionrow.kb-active', '"kb-active"',
                       'baton-keys-hint', 'j/k で移動'):
            self.assertIn(marker, SOURCE)
        self.assertIn('"ui:listkey": "一覧のキー操作"', SOURCE)
        self.assertIn("usagerow", SOURCE)
        self.assertIn("openQuickSwitch", SOURCE)
        self.assertIn("setAllCollapsed", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ListKeysTest(unittest.TestCase):
    def test_move_index(self):
        script = extract("kbMoveIndex") + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("empty", kbMoveIndex([], -1, 1), -1);
check("null", kbMoveIndex(null, -1, 1), -1);
check("first-down", kbMoveIndex(["a", "b", "c"], -1, 1), 0);
check("first-up", kbMoveIndex(["a", "b", "c"], -1, -1), 0);
check("step-down", kbMoveIndex(["a", "b", "c"], 0, 1), 1);
check("step-up", kbMoveIndex(["a", "b", "c"], 2, -1), 1);
check("clamp-bottom", kbMoveIndex(["a", "b", "c"], 2, 1), 2);
check("clamp-top", kbMoveIndex(["a", "b", "c"], 0, -1), 0);
check("out-of-range", kbMoveIndex(["a", "b"], 9, 1), 1);
check("single", kbMoveIndex(["a"], -1, 1), 0);
console.log("listkeys OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("listkeys OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
