import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- mobile view (shared, testable) ---"
END = "// --- /mobile view ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class MobileViewTest(unittest.TestCase):
    def test_chat_open_toggle(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = r'''
let narrow = false;
const window = { matchMedia: (query) => {
  if (query !== "(max-width:760px)") throw new Error("unexpected query " + query);
  return { matches: narrow };
}, addEventListener: () => {} };
''' + block + r'''
const classes = new Set();
const searchFocused = { value: false };
const fakeDocument = {
  body: { classList: { toggle: (name, on) => { on ? classes.add(name) : classes.delete(name); } } },
  getElementById: (id) => {
    if (id !== "search") throw new Error("unexpected id " + id);
    return { focus: () => { searchFocused.value = true; } };
  },
};
let cleared = 0;
function clearSelection() { cleared += 1; }
// setChatOpen は本文の位置を再適用する。このテストの塊には含まれないためスタブを置く。
function applyPendingLogScroll() {}
const document = fakeDocument;
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual));
    process.exit(1);
  }
}
setChatOpen(true);
check("add", [...classes], ["chat-open"]);
setChatOpen(true);
check("idempotent", [...classes], ["chat-open"]);
setChatOpen(false);
check("remove", [...classes], []);
backToList();
check("back-clears", cleared, 1);
check("back-focus", searchFocused.value, true);
check("back-no-chat", [...classes], []);
check("wide", isNarrowScreen(), false);
narrow = true;
check("narrow", isNarrowScreen(), true);
check("auto-wide-saved", shouldAutoOpenSession(null, false), true);
check("auto-wide-explicit", shouldAutoOpenSession("ses_1", false), true);
check("auto-narrow-saved", shouldAutoOpenSession(null, true), false);
check("auto-narrow-explicit", shouldAutoOpenSession("ses_1", true), true);
check("auto-narrow-empty", shouldAutoOpenSession("", true), false);
check("auto-wide-empty", shouldAutoOpenSession("", false), true);
check("url", sessionUrl("ses_1"), "?session=ses_1");
check("push-list-to-chat", historyMode(true, false, true), "push");
check("replace-chat-to-chat", historyMode(true, true, true), "replace");
check("replace-desktop", historyMode(false, false, true), "replace");
check("replace-first-load", historyMode(true, false, false), "replace");
console.log("mobileview OK");
'''
        # clearSelection はテスト側の定義を使うため、抽出ブロック内の
        # 参照を差し替えずにそのまま連結する（関数宣言の巻き上げで解決）。
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("mobileview OK", result.stdout)


class MobileLayoutTest(unittest.TestCase):
    def test_narrow_layout_does_not_widen_page(self):
        # スマホ幅では一覧の最小幅で横に広がらない（右端がはみ出す不具合の回帰）。
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn(".app { grid-template-columns:minmax(0,1fr); grid-template-rows:1fr;", source)
        self.assertIn("aside { border-right:0; padding-bottom:env(safe-area-inset-bottom); min-width:0; }", source)
        self.assertIn("body { overflow-x:hidden; }", source)
        self.assertIn(".md pre { overflow-x:auto; }", source)
        self.assertIn(".sessionrow { min-width:0; }", source)
        # 見出しの小ボタン（⚙・↑↓・バッジ）は36px化せず、行の高さを保つ。
        self.assertIn(".treenode .pset, .treenode .pmove, .treenode .fbadge, .treenode .pbadge { min-height:0; }", source)
        self.assertIn(".composer { border-top:1px solid var(--line); padding:10px 14px 8px; display:grid; grid-template-columns:minmax(0,1fr);", source)

    def test_touch_and_scroll_tuning(self):
        # タップ応答（ダブルタップズーム待ちの抑止）と引っ張りリロードの抑止。
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn("touch-action: manipulation;", source)
        self.assertIn("-webkit-tap-highlight-color: transparent;", source)
        self.assertIn("overscroll-behavior: contain;", source)
        self.assertIn(".sendrow #send { min-height:44px; flex:1 1 100%; }", source)
        self.assertIn('<textarea id="text" enterkeyhint="send"', source)


if __name__ == "__main__":
    unittest.main()
