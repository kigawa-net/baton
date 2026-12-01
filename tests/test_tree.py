import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- session tree (shared, testable) ---"
END = "// --- /session tree ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TreeTest(unittest.TestCase):
    def test_group(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("lastSeg", lastSeg("/home/kigawa/dev/infra"), "infra");
check("lastSeg-empty", lastSeg(""), "");
check("key-known", projectKeyOf({projectID: "p1"}, {p1: {}}), "p1");
check("key-unknown", projectKeyOf({projectID: "p9"}, {p1: {}}), "__other");
check("key-missing", projectKeyOf({}, {}), "__other");
const projects = [
  {id: "p1", name: "", directory: "/home/kigawa/dev/infra"},
  {id: "p2", name: "Web", directory: "/home/kigawa/dev/site"},
];
const sessions = [
  {id: "s1", projectID: "p1"},
  {id: "s2", projectID: "p2"},
  {id: "s3", projectID: "p1"},
  {id: "s4"},
];
const groups = groupSessions(sessions, projects);
check("groups", groups.map((g) => g.id), ["p1", "p2", "__other"]);
check("names", groups.map((g) => g.name), ["infra", "Web", "その他"]);
check("members", groups[0].sessions.map((s) => s.id), ["s1", "s3"]);
check("order", groupSessions(sessions, projects, ["p2", "p1"]).map((g) => g.id), ["p2", "p1", "__other"]);
check("order-unknown-last", groupSessions(sessions, projects, []).map((g) => g.id), ["p1", "p2", "__other"]);
check("empty", groupSessions([], projects), []);
console.log("tree OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("tree OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
