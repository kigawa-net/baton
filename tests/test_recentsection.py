import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- recent sessions (shared, testable) ---"
END = "// --- /recent sessions ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class RecentSessionsTest(unittest.TestCase):
    def test_recent_sessions(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const s = (id, updated) => ({ id, updated });
const sessions = [s("a", 100), s("b", 300), s("c", 200), s("d", 400)];
check("order-and-limit", recentSessions(sessions, 2, null).map((x) => x.id), ["d", "b"]);
check("exclude-current", recentSessions(sessions, 5, "d").map((x) => x.id), ["b", "c", "a"]);
check("no-updated", recentSessions([s("x"), s("y", 1)], 5, null).map((x) => x.id), ["y", "x"]);
check("empty", recentSessions([], 5, null), []);
console.log("recent OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("recent OK", result.stdout)


class RecentSectionWiringTest(unittest.TestCase):
    def test_prepended_only_when_grouped(self):
        # グループ表示かつ検索でないときだけ、先頭に「最新」を出す（フラットでは二重になる）。
        self.assertIn('groups = [{ id: "__recent"', SOURCE)
        self.assertIn("if (!flat && !searching && groups.length >= 2) {", SOURCE)

    def test_keeps_recency_order(self):
        # 「最新」の中身は未読などを優先せず、更新の新しい順を保つ。
        idx = SOURCE.index('groups = groups.map((group) => ({ ...group')
        block = SOURCE[idx:idx + 200]
        self.assertIn('group.id === "__recent"', block)
        self.assertIn("sortSessionsVisible", block)

    def test_no_double_counting(self):
        # 「最新」は各プロジェクトと同じ行が重複するため、合計集計からは除外する。
        self.assertIn('const dup = group.id === "__recent";', SOURCE)
        self.assertIn("if (!dup) unreadTotal += unread;", SOURCE)
        self.assertIn("const groupCost = dup ? -1 : sumCost(group.sessions);", SOURCE)

    def test_header_is_plain(self):
        # 「最新」のヘッダーはドラッグ不可・作成/設定ボタンなし・集計バッジなし。
        self.assertIn('const movable = group.id !== "__recent"', SOURCE)
        self.assertIn("if (!dup && unread > 0) {", SOURCE)
        self.assertIn("if (!dup && running > 0) {", SOURCE)
        self.assertIn("if (!dup && pendingCount > 0) {", SOURCE)

    def test_limit_constant(self):
        self.assertIn("const RECENT_SESSIONS_MAX = 5;", SOURCE)


if __name__ == "__main__":
    unittest.main()
