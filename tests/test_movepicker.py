import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- move picker (shared, testable) ---"
END = "// --- /move picker ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class MovePickerTest(unittest.TestCase):
    def test_join_and_normalize(self):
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
check("join-root", moveJoin("/", "repo"), "/repo");
check("join-dir", moveJoin("/home/kigawa/dev", "repo"), "/home/kigawa/dev/repo");
check("join-trailing", moveJoin("/home/kigawa/dev/", "repo"), "/home/kigawa/dev/repo");
check("join-empty", moveJoin("", "repo"), "/repo");
check("join-null", moveJoin(null, "repo"), "/repo");
check("normalize-plain", moveNormalize("/a/b"), "/a/b");
check("normalize-trailing", moveNormalize("/a/b///"), "/a/b");
check("normalize-root", moveNormalize("/"), "/");
check("normalize-space", moveNormalize("  /a/b  "), "/a/b");
check("normalize-empty", moveNormalize("   "), "");
check("normalize-null", moveNormalize(null), "");
console.log("movepicker OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("movepicker OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
