import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- mobile view (shared, testable) ---"
END = "// --- /mobile view ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class BackNavigationTest(unittest.TestCase):
    def test_history_and_popstate(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = r'''
const handlers = {};
const window = {
  matchMedia: () => ({ matches: false }),
  addEventListener: (type, fn) => { handlers[type] = fn; },
};
''' + block + r'''
const state = { allSessions: [], sessions: [], current: null };
let location = { search: "" };
const selected = [];
const cleared = [];
function selectSession(id, opts) { selected.push([id, !!(opts && opts.fromHistory)]); }
function clearSelection(opts) { cleared.push(!!(opts && opts.fromHistory)); }
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual));
    process.exit(1);
  }
}
check("push-changed", historyMode(true, true), "push");
check("replace-same", historyMode(true, false), "replace");
check("replace-first", historyMode(false, true), "replace");
check("seed-first-narrow", historySeed(false, true, true), true);
check("seed-first-wide", historySeed(false, false, true), false);
check("seed-ready", historySeed(true, true, true), false);
check("seed-unchanged", historySeed(false, true, false), false);
check("pop-list", popTarget("", "A", ["A", "B"]), null);
check("pop-list-idle", popTarget("", null, ["A"]), undefined);
check("pop-session", popTarget("?session=B", "A", ["A", "B"]), "B");
check("pop-same", popTarget("?session=A", "A", ["A", "B"]), undefined);
check("pop-unknown", popTarget("?session=X", "A", ["A", "B"]), null);
check("pop-unknown-idle", popTarget("?session=X", null, ["A"]), undefined);

if (!handlers.popstate) { console.error("popstate handler missing"); process.exit(1); }
state.allSessions = [{ id: "A" }, { id: "B" }];
state.current = { id: "A" };
location = { search: "?session=B" };
handlers.popstate();
check("handler-select", selected, [["B", true]]);
check("handler-select-no-clear", cleared, []);
state.current = { id: "B" };
location = { search: "" };
handlers.popstate();
check("handler-clear", cleared, [true]);
state.current = { id: "B" };
location = { search: "?session=X" };
handlers.popstate();
check("handler-unknown-clears", cleared, [true, true]);
state.current = null;
location = { search: "" };
handlers.popstate();
check("handler-idle", cleared, [true, true]);
check("handler-no-extra-select", selected, [["B", true]]);
console.log("backnav OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("backnav OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
