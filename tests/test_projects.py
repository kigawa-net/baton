import importlib.machinery
import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
ORDER_START = "// --- project order via drag & drop (shared, testable) ---"
ORDER_END = "// --- /project order ---"
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class ProjectOrderTest(unittest.TestCase):
    def test_apply_order(self):
        projects = [
            {"id": "a", "updated": 3},
            {"id": "b", "updated": 2},
            {"id": "c", "updated": 1},
        ]
        self.assertEqual(
            [p["id"] for p in baton.apply_project_order(projects, ["c", "a"])],
            ["c", "a", "b"],
        )
        self.assertEqual(
            [p["id"] for p in baton.apply_project_order(projects, [])],
            ["a", "b", "c"],
        )

    def test_save_load_roundtrip(self):
        original = baton.ORDER_FILE
        with tempfile.TemporaryDirectory() as directory:
            baton.ORDER_FILE = Path(directory) / "projects-order.json"
            try:
                self.assertEqual(baton.load_project_order(), [])
                baton.save_project_order(["x", "y", 123, None])
                self.assertEqual(baton.load_project_order(), ["x", "y"])
            finally:
                baton.ORDER_FILE = original

    def test_set_project_order_handler(self):
        original = baton.ORDER_FILE
        with tempfile.TemporaryDirectory() as directory:
            baton.ORDER_FILE = Path(directory) / "projects-order.json"
            try:
                handler = object.__new__(baton.Handler)
                result = handler.set_project_order({"ids": ["p1", "p2"]})
                self.assertEqual(result, {"order": ["p1", "p2"]})
                self.assertEqual(baton.load_project_order(), ["p1", "p2"])
                with self.assertRaises(baton.RelayError):
                    handler.set_project_order({"ids": "p1"})
                with self.assertRaises(baton.RelayError):
                    handler.set_project_order({})
            finally:
                baton.ORDER_FILE = original

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_move_js(self):
        block = SOURCE[SOURCE.index(ORDER_START) + len(ORDER_START):SOURCE.index(ORDER_END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
  console.log(name + " ok");
}
check("before", moveProjectOrder(["a", "b", "c"], "c", "a", false), ["c", "a", "b"]);
check("after", moveProjectOrder(["a", "b", "c"], "a", "c", true), ["b", "c", "a"]);
check("after-mid", moveProjectOrder(["a", "b", "c"], "a", "b", true), ["b", "a", "c"]);
check("same", moveProjectOrder(["a", "b"], "a", "a", false), null);
check("noop-before", moveProjectOrder(["a", "b", "c"], "a", "b", false), null);
check("noop-after", moveProjectOrder(["a", "b", "c"], "c", "b", true), null);
check("unknown-target", moveProjectOrder(["a", "b"], "b", "z", false), null);
console.log("order OK");
'''
        # same-target returns null (no-op); drop handler guards dragId === targetId first
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("order OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
