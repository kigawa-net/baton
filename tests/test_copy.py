import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
WEB_START = "// --- conversation copy (shared, testable) ---"
WEB_END = "// --- /conversation copy ---"
CLIENT_START = "// --- client update (shared, testable) ---"
CLIENT_END = "// --- /client update ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class CopyTest(unittest.TestCase):
    def test_format(self):
        block = SOURCE[SOURCE.index(WEB_START) + len(WEB_START):SOURCE.index(WEB_END)]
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


@unittest.skipUnless(shutil.which("node"), "node is required")
class ClientUpdateTest(unittest.TestCase):
    def test_should_auto_reload(self):
        block = SOURCE[SOURCE.index(CLIENT_START) + len(CLIENT_START):SOURCE.index(CLIENT_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("same", shouldAutoReload("1.0", "1.0", null, false, false), "none");
check("no-server", shouldAutoReload("", "1.0", null, false, false), "none");
check("done", shouldAutoReload("2.0", "1.0", "done", false, false), "none");
check("reload", shouldAutoReload("2.0", "1.0", null, false, false), "reload");
check("wait-draft", shouldAutoReload("2.0", "1.0", null, true, false), "wait");
check("wait-active", shouldAutoReload("2.0", "1.0", null, false, true), "wait");
check("waiting-then-idle", shouldAutoReload("2.0", "1.0", "waiting", false, false), "reload");
console.log("client-update OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("client-update OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
