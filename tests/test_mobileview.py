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
const state = { listScroll: 0 };
const classes = new Set();
const listBox = { scrollTop: 0 };
const fakeDocument = {
  body: { classList: {
    toggle: (name, on) => { on ? classes.add(name) : classes.delete(name); },
    contains: (name) => classes.has(name),
  } },
  getElementById: (id) => {
    if (id === "sessions") return listBox;
    throw new Error("unexpected id " + id);
  },
};
let cleared = 0;
function clearSelection() { cleared += 1; }
// setChatOpen は本文の位置を再適用する。このテストの塊には含まれないためスタブを置く。
function applyPendingLogScroll() {}
const document = fakeDocument;
// 位置の復元は次フレームでもう一度置く。テストでは溜めておいて明示的に流す。
const rafQueue = [];
function requestAnimationFrame(fn) { rafQueue.push(fn); }
function runRaf() { while (rafQueue.length) rafQueue.shift()(); }
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual));
    process.exit(1);
  }
}
listBox.scrollTop = 240;
setChatOpen(true);
check("add", [...classes], ["chat-open"]);
check("save-list-scroll", state.listScroll, 240);
// 非表示中は scrollTop が 0 になる。開き直しで上書きしない。
listBox.scrollTop = 0;
setChatOpen(true);
check("keep-list-scroll", state.listScroll, 240);
listBox.scrollTop = 0;
setChatOpen(false);
check("remove", [...classes], []);
check("restore-list-scroll", listBox.scrollTop, 240);
listBox.scrollTop = 0;
runRaf();
check("restore-list-scroll-frame", listBox.scrollTop, 240);
backToList();
check("back-clears", cleared, 1);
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
check("push-changed", historyMode(true, true), "push");
check("replace-same", historyMode(true, false), "replace");
check("replace-first-load", historyMode(false, true), "replace");
check("app-height-visual", appHeightPx({ height: 812, scale: 1 }, 900), 812);
check("app-height-keyboard", appHeightPx({ height: 500, scale: 1 }, 812), 500);
check("app-height-pinch", appHeightPx({ height: 400, scale: 2 }, 812), 0);
check("app-height-no-visual", appHeightPx(null, 700), 700);
check("app-height-empty", appHeightPx({ height: 0, scale: 1 }, 0), 0);
const rootStyle = { value: null, setProperty: (key, value) => { rootStyle.value = key + "=" + value; } };
const fakeWin = {
  visualViewport: { height: 480, scale: 1, addEventListener: (type, fn) => { fakeWin.vvResize = fn; } },
  innerHeight: 812,
  addEventListener: (type, fn) => { fakeWin.resize = fn; },
  document: { documentElement: { style: rootStyle } },
};
watchAppHeight(fakeWin);
check("watch-app-height", rootStyle.value, "--app-height=480px");
fakeWin.visualViewport.height = 812;
fakeWin.vvResize();
check("watch-keyboard-closed", rootStyle.value, "--app-height=812px");
fakeWin.visualViewport.scale = 2;
fakeWin.visualViewport.height = 300;
fakeWin.vvResize();
check("watch-pinch-ignored", rootStyle.value, "--app-height=812px");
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
        self.assertIn("height:var(--app-height, 100dvh); }", source)
        self.assertIn("aside { border-right:0; padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left); min-width:0; }", source)
        # ヘッダーを1行にして会話の表示領域を広げる（v0.10.561）。
        self.assertIn("header { flex-wrap:nowrap; gap:6px; padding:calc(6px + env(safe-area-inset-top))", source)
        self.assertIn(".log { padding:8px calc(8px + env(safe-area-inset-right)) 8px calc(8px + env(safe-area-inset-left)); }", source)
        self.assertIn("padding:8px calc(10px + env(safe-area-inset-right)) calc(6px + env(safe-area-inset-bottom))", source)
        self.assertIn(".msg { padding:8px 10px; margin-bottom:10px; font-size:15px; }", source)

    def test_mobile_chat_area_room(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        # 狭幅ではモデル・ターミナルを︙メニューへ移し、ヘッダーを1行に保つ。
        self.assertIn(".actions #model, .actions #terminal { display:none; }", source)
        self.assertIn(".actions .mobile-menu-item { display:block; }", source)
        self.assertIn('id="model-menu" class="secondary mobile-menu-item"', source)
        self.assertIn('id="terminal-menu" class="secondary mobile-menu-item"', source)
        # 入力欄と送信ボタンを同じ行にし、縦の行数を減らす。
        self.assertIn(".composer > .sendrow:not(.tools) { display:contents; }", source)
        self.assertIn(".composer #send { grid-column:2; grid-row:1;", source)
        # キーボード表示中（入力中）はチップ・閉じた添付案内を隠す。
        self.assertIn(".composer:focus-within > .chips.recent, .composer:focus-within > details:not([open]) { display:none; }", source)
        self.assertIn("body { overflow-x:hidden; }", source)
        self.assertIn("html, body { overflow:hidden; overscroll-behavior-y:none; }", source)
        self.assertIn(".md pre { overflow-x:auto; }", source)
        self.assertIn(".sessionrow { min-width:0; }", source)
        # 見出しの小ボタン（＋・バッジ）は40px化せず、行の高さを保つ。
        self.assertIn(".treenode .padd, .treenode .pbadge { min-height:0; }", source)
        self.assertIn(".composer { border-top:1px solid var(--line); padding:10px 14px 8px; display:grid; grid-template-columns:minmax(0,1fr);", source)

    def test_touch_and_scroll_tuning(self):
        # タップ応答（ダブルタップズーム待ちの抑止）と引っ張りリロードの抑止。
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn("touch-action: manipulation;", source)
        self.assertIn("-webkit-tap-highlight-color: transparent;", source)
        self.assertIn("overscroll-behavior: contain;", source)
        self.assertIn(".composer #send { grid-column:2; grid-row:1; align-self:start; min-height:44px; min-width:76px;", source)
        self.assertIn('<textarea id="text" enterkeyhint="send"', source)


if __name__ == "__main__":
    unittest.main()
