import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def block():
    # isUnread〜markAllRead だけ切り出す（後続の detectFinished 等は含めない）。
    start = SOURCE.index("function isUnread(session, seenUpdated, isCurrent)")
    estart = SOURCE.index("function markAllRead(sessions, storage, skip)")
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
class MarkAllReadTest(unittest.TestCase):
    def test_pure_helpers(self):
        script = block() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function memStore(data) {
  return {
    data: Object.assign({}, data),
    getItem(k) { return this.data[k] === undefined ? null : this.data[k]; },
    setItem(k, v) { this.data[k] = String(v); },
  };
}
const s1 = {id: "s1", updated: 200};
const s2 = {id: "s2", updated: 100};
const s3 = {id: "s3", updated: 300, archived: true};
// 未読2件のうち1件だけ残して既読化。
let st = memStore({"baton-read": JSON.stringify({s1: 100, s2: 200})});
check("changed", markAllRead([s1, s2, s3], st, []), 1);
check("s1-read", JSON.parse(st.data["baton-read"]).s1 >= 200, true);
check("archived-kept-unread", JSON.parse(st.data["baton-read"]).s3, undefined);
// 回答待ちは除外する。
st = memStore({});
check("skip", markAllRead([s1, s2], st, ["s1"]), 1);
check("skipped-stays", JSON.parse(st.data["baton-read"] || "{}").s1, undefined);
// 変化なしは何も書かない。
st = memStore({});
check("none", markAllRead([{id: "s9", updated: 0}], st, []), 0);
check("no-write", st.data["baton-read"], undefined);
console.log("markread OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("markread OK", result.stdout)


class MarkAllReadWiringTest(unittest.TestCase):
    def test_wiring(self):
        # 未読チェックの横から一括既読。回答待ちは残す。
        self.assertIn('id="mark-read"', SOURCE)
        self.assertIn("function markAllRead(sessions, storage, skip)", SOURCE)
        self.assertIn('$("mark-read").onclick', SOURCE)
        self.assertIn("isPendingQ(s.id)", SOURCE)
        self.assertIn("件を既読にしました", SOURCE)
        self.assertIn('"ui:mark-all-read"', SOURCE)
        # 未読が無いときは押せない＋件数入りのツールチップ。
        self.assertIn("markBtn.disabled = !unreadTotal;", SOURCE)
        self.assertIn("未読はありません", SOURCE)
        # スマホの一覧画面でも結果が見えるよう、サイドバーにも出す。
        self.assertIn('id="list-status"', SOURCE)
        self.assertIn("function setListStatus(text, ms, danger, undo)", SOURCE)
        self.assertIn("setListStatus(text);", SOURCE)
        # 接続エラーは一覧の下にも出す（スマホの一覧画面では赤帯が見えない）。
        self.assertIn("setListStatus(text, 0, true);", SOURCE)
        self.assertIn("#list-status.danger", SOURCE)
        # 未読のみ表示のまま全既読にしたら空にならないよう解除する。
        self.assertIn("if (isUnreadOnly() && !left) {", SOURCE)


if __name__ == "__main__":
    unittest.main()
