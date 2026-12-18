import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
CLIENT_START = "// --- client update (shared, testable) ---"
CLIENT_END = "// --- /client update ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class ClientUpdateTest(unittest.TestCase):
    def test_should_auto_reload(self):
        block = SOURCE[SOURCE.index(CLIENT_START) + len(CLIENT_START):SOURCE.index(CLIENT_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("same", shouldAutoReload("1.0", "1.0", null), "none");
check("no-server", shouldAutoReload("", "1.0", null), "none");
check("done", shouldAutoReload("2.0", "1.0", "done"), "none");
check("reload", shouldAutoReload("2.0", "1.0", null), "reload");
check("reload-with-draft", shouldAutoReload("2.0", "1.0", null), "reload");
check("waiting-then-clear", shouldAutoReload("2.0", "1.0", "waiting"), "reload");
check("label-same", healthLabel(true, "1.0", "1.0"), "online · v1.0");
check("label-stale", healthLabel(true, "2.0", "1.0"), "online · v2.0 (tab v1.0)");
check("label-offline", healthLabel(false, "", "1.0"), "offline");
console.log("client-update OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("client-update OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
