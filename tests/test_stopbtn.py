import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class StopButtonTest(unittest.TestCase):
    def test_header_stop_always_enabled_with_session(self):
        script = extract("updateHeader") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const els = {};
globalThis.$ = (id) => (els[id] = els[id] || { disabled: true, textContent: "", title: "" });
globalThis.syncMenuBadge = () => {};
let active = false;
globalThis.isActiveNow = () => active;
globalThis.state = { current: null, inboxCount: 0 };
updateHeader();
check("no-session-stop", els.stop.disabled, true);
globalThis.state.current = { id: "s", title: "T", directory: "/d" };
updateHeader();
check("idle-stop-enabled", els.stop.disabled, false);
active = true;
updateHeader();
check("active-stop-enabled", els.stop.disabled, false);
console.log("stopbtn OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("stopbtn OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class RewindGuardTest(unittest.TestCase):
    def test_running_blocks_rewind(self):
        script = extract("openRewind") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const statuses = [];
globalThis.setStatus = (t) => statuses.push(t);
globalThis.state = { current: { id: "s" } };
globalThis.isActiveNow = () => true;
let apiCalls = 0;
globalThis.api = async () => { apiCalls += 1; return {}; };
(async () => {
  await openRewind();
  check("status", statuses, ["実行中は巻き戻せません。停止してから行ってください"]);
  check("no-api", apiCalls, 0);
  console.log("rewindguard OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rewindguard OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
