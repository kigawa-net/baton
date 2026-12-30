import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
TREE_START = "// --- session tree (shared, testable) ---"
TREE_END = "// --- /session tree ---"
UNREAD_START = "// --- unread (shared, testable) ---"
UNREAD_END = "// --- /unread ---"
TOGGLE_START = "// --- toggle guard (shared, testable) ---"
TOGGLE_END = "// --- /toggle guard ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TreeTest(unittest.TestCase):
    def test_group(self):
        block = SOURCE[SOURCE.index(TREE_START) + len(TREE_START):SOURCE.index(TREE_END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("lastSeg", lastSeg("/home/kigawa/dev/infra"), "infra");
check("lastSeg-empty", lastSeg(""), "");
check("key-known", projectKeyOf({projectID: "p1"}, {p1: {}}), "p1");
check("key-unknown", projectKeyOf({projectID: "p9"}, {p1: {}}), "__other");
check("key-missing", projectKeyOf({}, {}), "__other");
const projects = [
  {id: "p1", name: "", directory: "/home/kigawa/dev/infra"},
  {id: "p2", name: "Web", directory: "/home/kigawa/dev/site"},
];
const sessions = [
  {id: "s1", projectID: "p1"},
  {id: "s2", projectID: "p2"},
  {id: "s3", projectID: "p1"},
  {id: "s4"},
];
const groups = groupSessions(sessions, projects);
check("groups", groups.map((g) => g.id), ["p1", "p2", "__other"]);
check("names", groups.map((g) => g.name), ["infra", "Web", "その他"]);
check("members", groups[0].sessions.map((s) => s.id), ["s1", "s3"]);
check("empty", groupSessions([], projects), []);
check("rep-2args", projectKeyOf({projectID: "p1"}, {p1: {}}), "p1");
const dupProjects = [
  {id: "p1", name: "", directory: "/home/kigawa/dev/infra"},
  {id: "p9", name: "", directory: "/home/kigawa/dev/infra"},
  {id: "p2", name: "Web", directory: "/home/kigawa/dev/site"},
];
const dupSessions = [
  {id: "s1", projectID: "p1"},
  {id: "s2", projectID: "p9"},
  {id: "s3", projectID: "p2"},
];
const dupGroups = groupSessions(dupSessions, dupProjects, ["p9", "p1", "p2"]);
check("dup-count", dupGroups.length, 2);
check("dup-rep", dupGroups[0].id, "p9");
check("dup-members", dupGroups[0].sessions.map((s) => s.id), ["s1", "s2"]);
check("dup-single", dupGroups[1].sessions.map((s) => s.id), ["s3"]);
const nodirGroups = groupSessions([{id: "s1", projectID: "p1"}], [{id: "p1", name: "N", directory: ""}]);
check("nodir-id", nodirGroups.map((g) => g.id), ["p1"]);
const flatGroups = visibleGroups(sessions, projects, undefined, true);
check("flat-count", flatGroups.length, 1);
check("flat-id", flatGroups[0].id, "__flat");
check("flat-members", flatGroups[0].sessions.map((s) => s.id), ["s1", "s2", "s3", "s4"]);
const grouped = visibleGroups(sessions, projects, undefined, false);
check("grouped-count", grouped.length, 3);
check("flat-empty", visibleGroups([], projects, undefined, true)[0].sessions, []);
const flagOf = (s) => ({ unread: s.id === "s2" || s.id === "s4", active: s.id === "s3" || s.id === "s4" });
check("sort-visible", sortSessionsVisible(
  [{id: "s1"}, {id: "s2"}, {id: "s3"}, {id: "s4"}], flagOf).map((s) => s.id),
  ["s2", "s1", "s3", "s4"]);
check("sort-stable", sortSessionsVisible([{id: "s1"}, {id: "s2"}], () => ({unread: false, active: false})).map((s) => s.id), ["s1", "s2"]);
check("sort-empty", sortSessionsVisible([], flagOf), []);
check("rank", [sessionRank(false, true, false), sessionRank(false, true, true), sessionRank(false, false, false), sessionRank(false, false, true), sessionRank(true, false, false), sessionRank(true, true, true)], [1, 3, 2, 3, 0, 0]);
console.log("tree OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("tree OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class UnreadTest(unittest.TestCase):
    def test_unread(self):
        block = SOURCE[SOURCE.index(UNREAD_START) + len(UNREAD_START):SOURCE.index(UNREAD_END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("unread-new", isUnread({updated: 200}, 100, false), true);
check("read", isUnread({updated: 100}, 100, false), false);
check("current", isUnread({updated: 200}, 100, true), false);
check("archived", isUnread({updated: 200, archived: true}, 100, false), false);
check("no-updated", isUnread({}, undefined, false), false);
const store = { _m: {}, getItem(k) { return this._m[k] ?? null; }, setItem(k, v) { this._m[k] = v; } };
check("load-empty", loadReadState(store), {});
markSessionRead({id: "s1", updated: 200}, store);
const seen = loadReadState(store)["s1"];
if (typeof seen !== "number" || !(seen >= 200)) { console.error("marked failed: got " + seen); process.exit(1); }
check("after-read", isUnread({id: "s1", updated: 200}, seen, false), false);
check("after-bump", isUnread({id: "s1", updated: Date.now() + 60000}, seen, false), true);
check("count", countUnread([{id: "s1", updated: 300}, {id: "s2", updated: 100}, {id: "s3"}], {s1: 200, s2: 100}, null), 1);
check("count-current", countUnread([{id: "s1", updated: 300}], {s1: 100}, "s1"), 0);
markSessionUnread({id: "s1"}, store);
check("after-unread", isUnread({id: "s1", updated: 300}, loadReadState(store)["s1"], false), true);
check("unread-missing", isUnread({id: "s9", updated: 300}, loadReadState(store)["s9"], false), true);
check("finish", detectFinished([{id: "a", active: true}, {id: "b", active: true}, {id: "c"}],
  [{id: "a"}, {id: "b", active: true}]), ["a"]);
check("finish-gone", detectFinished([{id: "a", active: true}], [{id: "b"}]), []);
check("finish-empty", detectFinished(null, null), []);
check("pending", hasPendingQuestion([{role: "question", pending: true}]), true);
check("answered", hasPendingQuestion([{role: "question", pending: false}]), false);
check("noquestion", hasPendingQuestion([{role: "user"}, {role: "assistant"}]), false);
check("empty", hasPendingQuestion([]), false);
check("null", hasPendingQuestion(null), false);
check("due-new", pendingCheckDue(undefined, 100, 0), true);
check("due-quiet", pendingCheckDue({at: 0, updated: 100, pending: false}, 100, 59 * 60 * 1000), false);
check("due-quiet-late", pendingCheckDue({at: 0, updated: 100, pending: false}, 100, 60 * 60 * 1000), true);
check("due-pending-idle", pendingCheckDue({at: 0, updated: 100, pending: true}, 100, 5 * 60 * 1000), false);
check("due-pending-idle-late", pendingCheckDue({at: 0, updated: 100, pending: true}, 100, 10 * 60 * 1000), true);
check("due-changed-early", pendingCheckDue({at: 0, updated: 100, pending: false}, 200, 30 * 1000), false);
check("due-changed", pendingCheckDue({at: 0, updated: 100, pending: false}, 200, 90 * 1000), true);
check("due-null-updated", pendingCheckDue({at: 0, updated: 100, pending: false}, null, 5 * 60 * 1000), false);
// 初回確認で pending=false が増えるだけでは再描画しない（❓表示は変わらない）。
const state = {pendingQ: {}, pendingQVer: 0};
check("pendingq-new-false-no-render", setPendingQ("s1", false, 100), false);
check("pendingq-new-false-ver", state.pendingQVer, 0);
check("pendingq-new-true-render", setPendingQ("s2", true, 100), true);
check("pendingq-new-true-ver", state.pendingQVer, 1);
check("pendingq-same-true-no-render", setPendingQ("s2", true, 101), false);
check("pendingq-true-to-false-render", setPendingQ("s2", false, 102), true);
check("pendingq-false-to-true-render", setPendingQ("s1", true, 103), true);
console.log("unread OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("unread OK", result.stdout)


class PendingCacheWiringTest(unittest.TestCase):
    def test_pending_checks_skip_unchanged_sessions(self):
        # session.updated が変わっていないセッションは回答待ちも変わらないので再確認しない。
        self.assertIn("function pendingCheckDue(entry, sessionUpdated, now)", SOURCE)
        self.assertIn("if (!pendingQStale(s.id, s.updated)) continue;", SOURCE)
        self.assertIn("setPendingQ(s.id, hasPendingQuestion(data.messages), s.updated)", SOURCE)
        self.assertIn("const PENDINGQ_IDLE_TTL_MS = 10 * 60 * 1000;", SOURCE)
        self.assertIn("const PENDINGQ_QUIET_TTL_MS = 60 * 60 * 1000;", SOURCE)
        self.assertIn("entry.pending ? PENDINGQ_IDLE_TTL_MS : PENDINGQ_QUIET_TTL_MS", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ToggleGuardTest(unittest.TestCase):
    def test_toggle_blocked(self):
        block = SOURCE[SOURCE.index(TOGGLE_START) + len(TOGGLE_START):SOURCE.index(TOGGLE_END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
// 500ms 以内の同じプロジェクトの再クリックは無視する（実測: 28%が1秒以内の再クリックで
// 開閉がすぐ元に戻されていた）。
check("first", toggleBlocked(undefined, 1000), false);
check("just-under", toggleBlocked(1000, 1499), true);
check("boundary", toggleBlocked(1000, 1500), false);
check("old", toggleBlocked(1000, 9999), false);
console.log("toggle OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("toggle OK", result.stdout)


class ToggleWiringTest(unittest.TestCase):
    def test_header_and_caret_use_guard(self):
        # 見出し・キャレット両方の開閉をガード越しにする。見出しの利用記録は
        # 実際に開閉したときだけ（連打の二重計上を防ぐ）。
        self.assertIn("function toggleProject(groupId)", SOURCE)
        self.assertIn("if (toggleBlocked(projectToggleAt[groupId], Date.now())) return false;", SOURCE)
        self.assertIn("if (!toggleProject(group.id)) return;", SOURCE)
        self.assertIn('usageRecord(localStorage, "ui:project-toggle");', SOURCE)
        caret = SOURCE[SOURCE.index("caret.onclick = (event) => {"):]
        self.assertIn("toggleProject(group.id);", caret[:caret.index("};")])


if __name__ == "__main__":
    unittest.main()
