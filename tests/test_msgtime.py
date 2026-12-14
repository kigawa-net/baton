import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def fn():
    start = SOURCE.index("function fmtMsgTime(ms, now)")
    depth, i = 0, SOURCE.index("{", start)
    while True:
        ch = SOURCE[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    return SOURCE[start:i + 1]


@unittest.skipUnless(shutil.which("node"), "node is required")
class MsgTimeTest(unittest.TestCase):
    def test_format(self):
        script = fn() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const base = new Date(2026, 11, 14, 15, 0, 0).getTime(); // 2026-12-14 15:00
check("today", fmtMsgTime(new Date(2026, 11, 14, 9, 5).getTime(), base), "09:05");
check("yesterday", fmtMsgTime(new Date(2026, 11, 13, 23, 59).getTime(), base), "昨日 23:59");
check("this-year", fmtMsgTime(new Date(2026, 0, 3, 7, 0).getTime(), base), "1/3 07:00");
check("older", fmtMsgTime(new Date(2025, 11, 31, 23, 0).getTime(), base), "2025/12/31");
check("empty", fmtMsgTime(0, base), "");
check("bad", fmtMsgTime("nope", base), "");
console.log("msgtime OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("msgtime OK", result.stdout)


class MsgTimeWiringTest(unittest.TestCase):
    def test_shown_in_tagrow(self):
        self.assertIn("function fmtMsgTime(ms, now)", SOURCE)
        self.assertIn('when.className = "msgtime";', SOURCE)
        self.assertIn("fmtMsgTime(message.time)", SOURCE)
        self.assertIn(".msg .tagrow .msgtime", SOURCE)


if __name__ == "__main__":
    unittest.main()
