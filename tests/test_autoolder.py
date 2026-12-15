import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "const AUTO_OLDER_PX = 32;"
END = "function scheduleAutoOlder() {"


class AutoOlderWiringTest(unittest.TestCase):
    def test_scroll_triggers_loading(self):
        self.assertIn("scheduleAutoOlder();", SOURCE)
        idx = SOURCE.index('$("log").addEventListener("scroll"')
        self.assertIn("scheduleAutoOlder();", SOURCE[idx:idx + 300])
        idx = SOURCE.index("function scheduleAutoOlder()")
        block = SOURCE[idx:idx + 900]
        self.assertIn("if (!shouldAutoOlder(opts)) return;", block)
        self.assertIn("showOlderMessages();", block)
        # 会話が隠れている（ファイル・ターミナル）ときは読み込まない。
        self.assertIn("if (!log || !logVisible()) return;", block)


@unittest.skipUnless(shutil.which("node"), "node is required")
class AutoOlderRuntimeTest(unittest.TestCase):
    def test_should_auto_older(self):
        script = SOURCE[SOURCE.index(START):SOURCE.index(END)] + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const base = {top: 0, scrollHeight: 2000, clientHeight: 500, loaded: 200, total: 500, busy: false};
check("at-top", shouldAutoOlder(base), true);
check("not-top", shouldAutoOlder({...base, top: 200}), false);
check("edge", shouldAutoOlder({...base, top: 32}), true);
check("all-loaded", shouldAutoOlder({...base, loaded: 500}), false);
check("not-scrollable", shouldAutoOlder({...base, scrollHeight: 500}), false);
check("busy", shouldAutoOlder({...base, busy: true}), false);
check("null", shouldAutoOlder(null), false);
check("strings", shouldAutoOlder({top: "0", scrollHeight: "2000", clientHeight: "500", loaded: "200", total: "500"}), true);
console.log("autoolder OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("autoolder OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
