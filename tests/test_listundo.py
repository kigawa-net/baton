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

    def test_toggle_archive_offers_undo(self):
        idx = SOURCE.index("async function toggleArchive(target)")
        block = SOURCE[idx:idx + 1600]
        # トグルなので、復元のあとならアーカイブへ戻せる。
        self.assertIn('label: archived ? "元に戻す" : "アーカイブに戻す",', block)
        self.assertIn("run: () => toggleArchive(session),", block)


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


if __name__ == "__main__":
    unittest.main()
