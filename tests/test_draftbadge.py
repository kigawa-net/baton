import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


@unittest.skipUnless(shutil.which("node"), "node is required")
class DraftHelpersTest(unittest.TestCase):
    def test_helpers(self):
        start = SOURCE.index("function draftKeyFor(sessionId)")
        estart = SOURCE.index("function loadDraftFor(sessionId, storage)")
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
        script = SOURCE[start:i + 1] + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("key", draftKeyFor("ses_1"), "baton-draft-ses_1");
check("text", hasDraftText("hi"), true);
check("blank", hasDraftText("   \n "), false);
check("empty", hasDraftText(""), false);
check("null", hasDraftText(null), false);
const store = {data: {"baton-draft-ses_1": "draft"}, getItem(k) { return this.data[k] ?? null; }};
check("load", loadDraftFor("ses_1", store), "draft");
check("missing", loadDraftFor("ses_2", store), "");
console.log("draft OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("draft OK", result.stdout)


class DraftBadgeTest(unittest.TestCase):
    def test_badge(self):
        # 現在のセッション以外で下書きが残っていれば一覧に「下書き」を出す。
        self.assertIn('tail.push("下書き")', SOURCE)
        self.assertIn("hasDraftText(loadDraftFor(session.id))", SOURCE)
        # 畳んだプロジェクト見出しにも件数バッジを出す。
        self.assertIn('dbadge.textContent = "✎" + draftCount;', SOURCE)
        # 「最新」（__recent）はプロジェクト行と重複するため数えない。
        self.assertIn("const draftCount = dup ? 0 : group.sessions.filter", SOURCE)
        self.assertIn("、下書き \" + drafts + \"件\"", SOURCE)


if __name__ == "__main__":
    unittest.main()
