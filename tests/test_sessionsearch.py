import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def helpers():
    start = SOURCE.index("function sessionMatchesQuery(session, query)")
    estart = SOURCE.index("function filterSessionsByQuery(sessions, query)")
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
    return SOURCE[start:i + 1]


@unittest.skipUnless(shutil.which("node"), "node is required")
class SessionSearchTest(unittest.TestCase):
    def test_matching(self):
        script = helpers() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const s = {id: "ses_A1", title: "認証の修正", directory: "/home/kigawa/dev/infra"};
check("title", sessionMatchesQuery(s, "認証"), true);
check("path", sessionMatchesQuery(s, "infra"), true);
check("id", sessionMatchesQuery(s, "ses_a1"), true);
check("case", sessionMatchesQuery(s, "INFRA"), true);
check("and", sessionMatchesQuery(s, "認証 infra"), true);
check("and-miss", sessionMatchesQuery(s, "認証 nope"), false);
check("empty", sessionMatchesQuery(s, "  "), true);
check("null-session", sessionMatchesQuery(null, "x"), false);
const list = [s, {id: "ses_B", title: "別件", directory: "/tmp"}, null];
check("filter", filterSessionsByQuery(list, "infra").map((x) => x.id), ["ses_A1"]);
check("filter-all", filterSessionsByQuery(list, "").length, 3);
check("filter-none", filterSessionsByQuery(list, "zzz"), []);
console.log("search OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("search OK", result.stdout)


class SessionSearchWiringTest(unittest.TestCase):
    def test_local_filter(self):
        # 入力中は通信せず、取得済みの一覧を絞り直す。
        self.assertIn("state.allSessions = fetched;", SOURCE)
        self.assertIn("state.sessions = filterSessionsByQuery(state.allSessions, $(\"search\").value.trim());", SOURCE)
        self.assertIn("function applySessionSearch()", SOURCE)
        self.assertIn("state.searchTimer = setTimeout(() => applySessionSearch(), 120);", SOURCE)
        self.assertNotIn('params.set("search", query);', SOURCE)
        # 絞り込み中でも全件を基準にする箇所（件数・既読・⌘K・設定パネル）。
        self.assertIn("const totalCount = (state.allSessions.length ? state.allSessions : state.sessions).length;", SOURCE)
        self.assertIn("quickFilter(state.allSessions.length ? state.allSessions : state.sessions", SOURCE)
        self.assertIn("const changed = markAllRead(all, localStorage, skip);", SOURCE)
        self.assertIn("タイトル・パスで検索", SOURCE)


if __name__ == "__main__":
    unittest.main()
