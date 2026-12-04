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
class RecentEntriesTest(unittest.TestCase):
    def test_filter_order_dedupe(self):
        script = extract("isRecentSafe") + extract("recentEntries") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("cjk", isRecentSafe("進めて"), true);
check("short-ascii", isRecentSafe("watch"), true);
check("long-ascii", isRecentSafe("abcdefghijklm"), false);
check("uuid", isRecentSafe("5326b4aa-c743-425c-9f97-b515001ae787"), false);
check("newline", isRecentSafe("line1\nline2"), false);
check("empty", isRecentSafe(""), false);
check("null", isRecentSafe(null), false);
const hist = ["進めて", "日本語", "進めて", "watch", "abcdefghijklm",
  "5326b4aa-c743-425c-9f97-b515001ae787", "line1\nline2", "マージせず進めて",
  "123456789012345678901234"];
check("recent", recentEntries(hist, 10), ["マージせず進めて", "watch", "進めて", "日本語"]);
check("limit", recentEntries(hist, 2), ["マージせず進めて", "watch"]);
check("empty-hist", recentEntries(null, 6), []);
console.log("recent OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("recent OK", result.stdout)


class RecentChipsWiringTest(unittest.TestCase):
    def test_ui(self):
        self.assertIn('id="recent"', SOURCE)
        self.assertIn("function renderRecent", SOURCE)
        self.assertIn("function useRecent", SOURCE)
        self.assertIn('"ui:recent"', SOURCE)
        self.assertIn("renderRecent(state.hist);", SOURCE)


if __name__ == "__main__":
    unittest.main()
