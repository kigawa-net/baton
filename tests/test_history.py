import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- input history (per session) ---"
END = "// --- /input history ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class HistoryTest(unittest.TestCase):
    def test_history(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    console.error(name + " failed: got " + a + " want " + e);
    process.exit(1);
  }
}
// push: 空は無視、連続重複は無視、100件上限
check("push-empty", histPush(["a"], "  "), ["a"]);
check("push-dedupe", histPush(["a"], "a"), ["a"]);
check("push-ok", histPush(["a"], "b"), ["a", "b"]);
const big = Array.from({length: 105}, (_, i) => "m" + i);
check("push-limit", histPush(big, "new").length, 100);

// navigate: up/down with draft restore
let h = ["a", "b"];
let r = histNavigate(h, 2, -1, "draft");
check("up-from-draft", [r.idx, r.value], [1, "b"]);
r = histNavigate(h, 1, -1, "draft");
check("up-again", [r.idx, r.value], [0, "a"]);
r = histNavigate(h, 0, -1, "draft");
check("up-at-top-stays", [r.idx, r.value], [0, "a"]);
r = histNavigate(h, 0, 1, "draft");
check("down", [r.idx, r.value], [1, "b"]);
r = histNavigate(h, 1, 1, "draft");
check("down-to-draft", [r.idx, r.value], [2, "draft"]);
// empty history stays on draft
r = histNavigate([], 0, -1, "draft");
check("empty", [r.idx, r.value], [0, "draft"]);

// storage round-trip with 100 cap
const store = { _m: {}, getItem(k) { return this._m[k] ?? null; }, setItem(k, v) { this._m[k] = v; } };
histSave("ses_1", big.concat(["last"]), store);
const loaded = histLoad("ses_1", store);
check("storage-cap", loaded.length, 100);
check("storage-last", loaded[loaded.length - 1], "last");
check("key", histKey("ses_1"), "baton-history-ses_1");
console.log("history OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("history OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
