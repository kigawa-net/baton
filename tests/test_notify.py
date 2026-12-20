import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- background notify (shared, testable) ---"
END = "// --- /background notify ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class NotifyTest(unittest.TestCase):
    def test_notify(self):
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
// done: running -> idle without pending question
check("done-ok", shouldNotifyDone(true, false, false), true);
check("done-still-running", shouldNotifyDone(true, true, false), false);
check("done-was-idle", shouldNotifyDone(false, false, false), false);
check("done-with-pending", shouldNotifyDone(true, false, true), false);
// question: false -> true
check("q-new", shouldNotifyQuestion(false, true), true);
check("q-still-pending", shouldNotifyQuestion(true, true), false);
check("q-cleared", shouldNotifyQuestion(true, false), false);
check("q-none", shouldNotifyQuestion(false, false), false);
// first pending question text
check("first-q", firstPendingQuestion([
  {role: "user", text: "hi"},
  {role: "question", pending: false, text: "old"},
  {role: "question", pending: true, text: "answer me?"},
]), "answer me?");
check("first-q-none", firstPendingQuestion([{role: "user", text: "hi"}]), "");
check("first-q-empty", firstPendingQuestion([]), "");
// title composition
check("title-plain", composeTitle(false, false), "Baton");
check("title-unread", composeTitle(true, false), "(●) Baton");
check("title-running", composeTitle(false, true), "(▶) Baton");
check("title-both", composeTitle(true, true), "(▶●) Baton");
check("title-pending", composeTitle(false, false, true), "(❓) Baton");
check("title-pending-n", composeTitle(false, false, 3), "(❓3) Baton");
check("title-all", composeTitle(true, true, true), "(▶●❓) Baton");
check("title-unread-n", composeTitle(true, false, 0, 3), "(●3) Baton");
check("title-unread-many", composeTitle(true, false, 0, 12), "(●9+) Baton");
check("title-unread-zero", composeTitle(true, false, 0, 0), "(●) Baton");
check("title-all-n", composeTitle(true, true, 2, 4), "(▶●4❓2) Baton");
console.log("notify OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("notify OK", result.stdout)


class PendingQWiringTest(unittest.TestCase):
    def test_pending_surface(self):
        self.assertIn("knownPending", SOURCE)
        self.assertIn("回答待ちの質問を開く", SOURCE)
        self.assertIn('"pbadge"', SOURCE)
        self.assertIn("pendingTotal", SOURCE)
        self.assertIn('"❓ "', SOURCE)
        self.assertIn("selectSession(target.id, {reveal: true})", SOURCE)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("node"), "node is required")
class NotifyDefaultOnTest(unittest.TestCase):
    def test_default_on(self):
        # 未設定なら ON（0回だった原因はデフォルトOFF）。OFF は "0" で明示する。
        start = SOURCE.index("function notifyEnabled() {")
        end = SOURCE.index("function syncNotifyButton()")
        block = SOURCE[start:end]
        script = r'''
const store = {};
const localStorage = { getItem: (k) => (k in store ? store[k] : null) };
''' + block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: " + actual); process.exit(1); }
}
check("unset-on", notifyEnabled(), true);
store["baton-notify"] = "0";
check("explicit-off", notifyEnabled(), false);
store["baton-notify"] = "1";
check("explicit-on", notifyEnabled(), true);
console.log("notifydefault OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("notifydefault OK", result.stdout)
