import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ListUndoWiringTest(unittest.TestCase):
    def test_undo_button_in_list_status(self):
        # 一覧の下の結果表示に「元に戻す」を添える（復元導線が利用統計0回のため）。
        self.assertIn('btn.className = "listundo";', SOURCE)
        idx = SOURCE.index("btn.onclick = () => {")
        block = SOURCE[idx:idx + 300]
        self.assertIn('usageRecord(localStorage, "ui:undo");', block)
        self.assertIn("undo.run();", block)
        self.assertIn('"ui:undo": "元に戻す",', SOURCE)
        self.assertIn("#list-status .listundo {", SOURCE)
        self.assertIn("const btn = document.createElement(\"button\");", SOURCE)
        # 元に戻すは実際に4.4〜4.7秒後に押された（10日間で ui:undo 2回）。
        # 5秒だと間に合わないことがあるため10秒表示する。
        self.assertIn("const LIST_UNDO_MS = 10000;", SOURCE)
        archive_block = SOURCE[SOURCE.index("async function toggleArchive(target, button)"):
                               SOURCE.index("async function removeSession()")]
        self.assertIn("setListStatus(note, LIST_UNDO_MS, undefined, {", archive_block)

    def test_toggle_archive_offers_undo(self):
        idx = SOURCE.index("async function toggleArchive(target, button)")
        block = SOURCE[idx:SOURCE.index("async function removeSession()", idx)]
        # トグルなので、復元のあとならアーカイブへ戻せる。
        self.assertIn('label: archived ? "元に戻す" : "アーカイブに戻す",', block)
        # 古い session のままだと archived が操作前のままで元に戻せないため、
        # 最新の一覧から引き直す（v0.10.529）。元に戻したら元のセッションへ戻す（v0.10.530）。
        self.assertIn("function archiveUndoTarget(pool, session, archivedAfter)", SOURCE)
        self.assertIn("function shouldReopenAfterArchiveUndo(", SOURCE)
        self.assertIn("run: undo,", block)
        self.assertIn("await toggleArchive(archiveUndoTarget(pool, session, archived));", block)
        self.assertIn("if (shouldReopenAfterArchiveUndo(archived, wasCurrent,", block)
        self.assertIn("await selectSession(id);", block)
        self.assertNotIn("run: () => toggleArchive(session),", block)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ListUndoRuntimeTest(unittest.TestCase):
    def test_click_runs_undo(self):
        start = SOURCE.index("function setListStatus(text, ms, danger, undo)")
        end = SOURCE.index("function fail(error)")
        block = SOURCE[start:end]
        script = r'''
const els = {};
function makeEl() {
  return {
    textContent: "", children: [],
    classList: { toggle() {}, contains() { return false; } },
    appendChild(node) { this.children.push(node); },
    onclick: null,
  };
}
els["list-status"] = makeEl();
function $(id) { return els[id]; }
global.document = {
  createElement: () => ({ className: "", textContent: "", type: "", onclick: null }),
  createTextNode: (t) => ({ text: t }),
};
let listStatusTimer = null;
function clearTimeout() {}
function setTimeout(fn, ms) { listStatusTimer = fn; return 1; }
''' + block + r'''
const usage = {};
const localStorage = {};
function usageRecord(_store, key) { usage[key] = (usage[key] || 0) + 1; }
function usageRecordServer(key) { usage[key] = (usage[key] || 0) + 1; }
let calls = 0;
setListStatus("アーカイブしました", undefined, undefined,
              { label: "元に戻す", run: () => { calls += 1; } });
const btn = els["list-status"].children.find((c) => c.className === "listundo");
if (!btn) { console.error("undo button missing"); process.exit(1); }
if (btn.textContent !== "元に戻す") { console.error("label wrong: " + btn.textContent); process.exit(1); }
btn.onclick();
if (calls !== 1) { console.error("undo not run: " + calls); process.exit(1); }
if (usage["ui:undo"] !== 2) {
  console.error("undo not measured: " + JSON.stringify(usage)); process.exit(1);
}
// undo なしの呼び出しは従来どおりボタンを付けない。
els["list-status"].children = [];
setListStatus("修復しました", 0, false);
if (els["list-status"].children.some((c) => c.className === "listundo")) {
  console.error("unexpected undo button"); process.exit(1);
}
console.log("listundo OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("listundo OK", result.stdout)

    def test_archive_undo_uses_fresh_archived_state(self):
        start = SOURCE.index("function archiveUndoTarget(pool, session, archivedAfter)")
        end = SOURCE.index("// target は一覧の行ボタンから渡すセッション", start)
        block = SOURCE[start:end]
        script = r'''
''' + block + r'''
const old = { id: "s1", archived: false, title: "old" };
// 一覧に残っている（アーカイブ表示中など）なら最新のオブジェクトを使う。
const fresh = { id: "s1", archived: true, title: "fresh" };
if (archiveUndoTarget([fresh], old, true) !== fresh) {
  console.error("fresh not used"); process.exit(1);
}
// 一覧から消えていても、操作後の archived を持たせる（これで次は復元になる）。
const hidden = archiveUndoTarget([], old, true);
if (hidden === old || hidden.archived !== true || hidden.id !== "s1") {
  console.error("hidden fallback wrong: " + JSON.stringify(hidden)); process.exit(1);
}
// 復元のあとに「アーカイブに戻す」を押したら、操作後の false を持たせる。
const restored = archiveUndoTarget([], { id: "s1", archived: true }, false);
if (restored.archived !== false) {
  console.error("restore undo wrong: " + JSON.stringify(restored)); process.exit(1);
}
console.log("archiveUndoTarget OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("archiveUndoTarget OK", result.stdout)

    def test_reopen_after_undo_only_for_current_archive(self):
        start = SOURCE.index("function shouldReopenAfterArchiveUndo(")
        end = SOURCE.index("// target は一覧の行ボタンから渡すセッション", start)
        block = SOURCE[start:end]
        script = r'''
''' + block + r'''
const restored = { id: "s1", archived: false };
if (!shouldReopenAfterArchiveUndo(true, true, "s2", "s1", restored)) {
  console.error("should reopen"); process.exit(1);
}
if (shouldReopenAfterArchiveUndo(false, true, "s2", "s1", restored)) {
  console.error("restore undo must not reopen"); process.exit(1);
}
if (shouldReopenAfterArchiveUndo(true, false, "s2", "s1", restored)) {
  console.error("row archive must not switch"); process.exit(1);
}
if (shouldReopenAfterArchiveUndo(true, true, "s1", "s1", restored)) {
  console.error("already current"); process.exit(1);
}
if (shouldReopenAfterArchiveUndo(true, true, "s2", "s1", { id: "s1", archived: true })) {
  console.error("not restored"); process.exit(1);
}
console.log("reopen OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("reopen OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
