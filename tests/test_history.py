import importlib.machinery
import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
HIST_START = "// --- input history (per session) ---"
HIST_END = "// --- /input history ---"
START = HIST_START
END = HIST_END
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class HistoryStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = baton.HISTORY_FILE
        baton.HISTORY_FILE = Path(self.tmp.name) / "history.json"

    def tearDown(self):
        baton.HISTORY_FILE = self.orig
        self.tmp.cleanup()

    def test_append_and_get(self):
        self.assertEqual(baton.history_append("ses_1", "hello"), ["hello"])
        self.assertEqual(baton.history_get("ses_1"), ["hello"])

    def test_blank_and_dedupe(self):
        baton.history_append("ses_1", "  ")
        baton.history_append("ses_1", "a")
        baton.history_append("ses_1", "a")
        self.assertEqual(baton.history_get("ses_1"), ["a"])

    def test_bulk_entries(self):
        out = baton.history_append("ses_1", ["a", "", "a", "b"])
        self.assertEqual(out, ["a", "b"])

    def test_limit(self):
        baton.history_append("ses_1", ["m%d" % i for i in range(105)])
        self.assertEqual(len(baton.history_get("ses_1")), 100)
        self.assertEqual(baton.history_get("ses_1")[-1], "m104")

    def test_other_session_isolated(self):
        baton.history_append("ses_1", "a")
        baton.history_append("ses_2", "b")
        self.assertEqual(baton.history_get("ses_1"), ["a"])
        self.assertEqual(baton.history_get("ses_2"), ["b"])

    def test_bad_session_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.history_append("nope", "a")
        with self.assertRaises(baton.RelayError):
            baton.history_get("nope")

    def test_missing_text_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.history_append("ses_1", None)

    def test_persistence(self):
        baton.history_append("ses_1", "keep")
        self.assertEqual(baton.load_history()["ses_1"]["entries"], ["keep"])

    def test_session_cap(self):
        orig = baton.HISTORY_SESSIONS_LIMIT
        baton.HISTORY_SESSIONS_LIMIT = 3
        try:
            for i in range(5):
                baton.history_append("ses_%d" % i, "x")
            data = baton.load_history()
            self.assertEqual(len(data), 3)
            self.assertIn("ses_4", data)
        finally:
            baton.HISTORY_SESSIONS_LIMIT = orig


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
