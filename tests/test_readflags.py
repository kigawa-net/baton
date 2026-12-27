import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- unread (shared, testable) ---"
END = "// --- /unread ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class ReadFlagsTest(unittest.TestCase):
    def test_read_flags(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const store = { _m: {}, getItem(k) { return this._m[k] ?? null; }, setItem(k, v) { this._m[k] = v; } };
const sessions = [
  {id: "s1", updated: 100},
  {id: "s2", updated: 500},
  {id: "s3", updated: 100, archived: true},
];
// まだ見ていない：s1・s2 は未読、アーカイブは未読に数えない。
check("initial", readFlagsOf(sessions, {}, null), {s1: 1, s2: 1, s3: 0});

// 見た時刻が更新時刻以降なら既読。
markSessionRead(sessions[0], store);
check("after-read", readFlagsOf(sessions, loadReadState(store), null), {s1: 0, s2: 1, s3: 0});

// 見るたびに時刻は進むが、未読かどうかが同じなら署名は変わらない。
// （時刻のまま署名に使うと、実行中の表示のたびに一覧を作り直すことになる。）
const first = JSON.stringify(readFlagsOf(sessions, loadReadState(store), null));
const t0 = loadReadState(store).s1;
const realNow = Date.now;
Date.now = () => t0 + 60000;   // 1分あとにもう一度見た
markSessionRead(sessions[0], store);
check("restamp-advances-time", loadReadState(store).s1 > t0, true);
check("restamp-same-flags", JSON.stringify(readFlagsOf(sessions, loadReadState(store), null)), first);
Date.now = realNow;

// 今開いているセッションは未読にしない。
check("current", readFlagsOf(sessions, {}, "s2"), {s1: 1, s2: 0, s3: 0});

// 完了などで未読へ戻すと値が変わる（一覧を作り直す必要がある）。
markSessionRead(sessions[1], store);
const read = readFlagsOf(sessions, loadReadState(store), null);
markSessionUnread(sessions[1], store);
check("unread-again", [read.s2, readFlagsOf(sessions, loadReadState(store), null).s2], [0, 1]);

// 新しい発言（updated が既読時刻より新しくなる）で未読へ戻る。
markSessionRead(sessions[0], store);
const before = readFlagsOf(sessions, loadReadState(store), null);
const bumped = [{id: "s1", updated: Date.now() + 1000}, sessions[1], sessions[2]];
check("new-message-unread", [before.s1, readFlagsOf(bumped, loadReadState(store), null).s1], [0, 1]);

// 入力は書き換えない・空は空。
check("no-mutate", sessions[0], {id: "s1", updated: 100});
check("empty", readFlagsOf([], {s1: 5}, null), {});
check("null", [readFlagsOf(null, null, null), readFlagsOf(undefined, {}, "")], [{}, {}]);
console.log("readflags OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("readflags OK", result.stdout)


class ReadFlagsWiringTest(unittest.TestCase):
    def test_render_sessions_signs_read_flags(self):
        # 一覧の署名は、既読の時刻ではなく未読かどうかで作る。
        idx = SOURCE.index("function renderSessions() {")
        block = SOURCE[idx:idx + 1500]
        self.assertIn("readFlagsOf(state.sessions, readState, currentId)", block)
        self.assertNotIn("state.projects, readState,", block)
        # 描画に使う実際の既読状態はそのまま（時刻は isUnread が比べる）。
        self.assertIn("const readState = loadReadState(localStorage);", block)

    def test_marks_read_unchanged(self):
        # 既読にする操作自体は変えない（見た時刻を書く・完了で未読に戻す）。
        idx = SOURCE.index("function markSessionRead(session, storage) {")
        block = SOURCE[idx:idx + 400]
        self.assertIn("readState[session.id] = Date.now();", block)
        self.assertIn("saveReadState(readState, storage);", block)


if __name__ == "__main__":
    unittest.main()
