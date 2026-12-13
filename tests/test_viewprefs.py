import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


@unittest.skipUnless(shutil.which("node"), "node is required")
class ViewPrefsTest(unittest.TestCase):
    def test_archived_pref(self):
        start = SOURCE.index("function isArchivedView()")
        estart = SOURCE.index("function setArchivedView(on)")
        depth, i = 0, SOURCE.index("{", estart)
        while True:
            ch = SOURCE[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        script = "const localStorage = {data: {}, getItem(k) { return this.data[k] ?? null; }, setItem(k, v) { this.data[k] = String(v); }, removeItem(k) { delete this.data[k]; }};\n" + SOURCE[start:i + 1] + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("default-off", isArchivedView(), false);
setArchivedView(true);
check("on", isArchivedView(), true);
setArchivedView(false);
check("off", isArchivedView(), false);
console.log("viewprefs OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("viewprefs OK", result.stdout)


class ViewPrefsWiringTest(unittest.TestCase):
    def test_archived_wiring(self):
        # アーカイブ表示も他の表示設定と同じく記憶・復元する。
        self.assertIn("function isArchivedView()", SOURCE)
        self.assertIn("function setArchivedView(on)", SOURCE)
        self.assertIn("baton-archived", SOURCE)
        self.assertIn("setArchivedView($(\"archived\").checked);", SOURCE)
        self.assertIn("$(\"archived\").checked = isArchivedView();", SOURCE)


if __name__ == "__main__":
    unittest.main()
