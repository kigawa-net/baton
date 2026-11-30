import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- conversation copy (shared, testable) ---"
END = "// --- /conversation copy ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class CopyTest(unittest.TestCase):
    def test_format(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("empty", formatConversation([]), "");
check("roles", formatConversation([
  {role: "user", text: "hi"},
  {role: "assistant", text: "**hey**"},
]), "## あなた\n\nhi\n\n---\n\n## OpenCode\n\n**hey**");
check("missing-text", formatConversation([{role: "user"}]), "## あなた\n\n");
console.log("copy OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("copy OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
