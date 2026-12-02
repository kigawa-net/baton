import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
PATH_START = "// --- file path (shared, testable) ---"
PATH_END = "// --- /file path ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class FileNavTest(unittest.TestCase):
    def test_parent_dir(self):
        block = SOURCE[SOURCE.index(PATH_START) + len(PATH_START):SOURCE.index(PATH_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
check("basic", parentDir("/a/b/c"), "/a/b");
check("root-child", parentDir("/a"), "/");
check("root", parentDir("/"), "/");
check("trailing", parentDir("/a/b/"), "/a");
check("empty", parentDir(""), ".");
check("relative", parentDir("a/b"), "a");
check("relative-single", parentDir("a"), ".");
console.log("filenav OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("filenav OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
