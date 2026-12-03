import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- usage (shared, testable) ---"
END = "// --- /usage ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class UsageTest(unittest.TestCase):
    def test_record_and_top(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const m = {};
const store = { getItem(k) { return k in m ? m[k] : null; }, setItem(k, v) { m[k] = String(v); }, removeItem(k) { delete m[k]; } };
check("first", usageRecord(store, "ui:send"), 1);
check("second", usageRecord(store, "ui:send"), 2);
usageRecord(store, "ui:stop");
check("top", usageTop(store, 5), [["ui:send", 2], ["ui:stop", 1]]);
check("limit", usageTop(store, 1), [["ui:send", 2]]);
usageReset(store);
check("reset", usageTop(store, 5), []);
check("broken-json", usageRecord({getItem: () => "{bad", setItem: () => { throw new Error("x"); }}, "ui:send"), 1);
check("day", usageDay(Date.UTC(2026, 11, 3, 15, 0, 0)), "2026-12-03");
usageReset(store);
for (let i = 0; i < 505; i++) usageLog(store, "ui:send", Date.UTC(2026, 11, 3) + i * 1000);
const stats = usageStats(store);
check("cap", stats.total, 500);
check("recent-first", stats.recent[0].k, "ui:send");
check("byday", stats.byDay, [["2026-12-03", 500]]);
usageLog(store, "ui:stop", Date.UTC(2026, 11, 4));
const stats2 = usageStats(store);
check("twodays", stats2.byDay, [["2026-12-04", 1], ["2026-12-03", 499]]);
check("bykey", stats2.byKey, [["ui:send", 499], ["ui:stop", 1]]);
check("since", typeof stats2.since, "number");
check("order", usageOrder(["a", "b", "c"], {a: 1, b: 5, c: 5}), ["b", "c", "a"]);
check("order-empty", usageOrder([], {}), []);
check("order-missing", usageOrder(["x", "y"], {}), ["x", "y"]);
console.log("usage OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("usage OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
