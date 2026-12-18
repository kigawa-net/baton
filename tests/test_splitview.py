import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- split view (shared, testable) ---"
END = "// --- /split view ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class SplitViewTest(unittest.TestCase):
    def test_pref_and_active(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
function memStore(initial) {
  const m = Object.assign({}, initial);
  return {
    getItem: (k) => (k in m ? m[k] : null),
    setItem: (k, v) => { m[k] = String(v); },
    removeItem: (k) => { delete m[k]; },
    _m: m,
  };
}
// 既定は分割する。
check("default-on", loadSplitPref(memStore({})), true);
check("explicit-on", loadSplitPref(memStore({"baton-split": "1"})), true);
check("explicit-off", loadSplitPref(memStore({"baton-split": "0"})), false);
// 保存はオンで消去・オフで記録。
const s1 = memStore({});
saveSplitPref(s1, true);
check("save-on-removes", ("baton-split" in s1._m), false);
saveSplitPref(s1, false);
check("save-off-writes", s1._m["baton-split"], "0");
check("roundtrip", loadSplitPref(s1), false);
// 狭幅・パネル閉・設定オフでは分割しない。
check("desktop-panel", splitActive(true, false, true), true);
check("narrow", splitActive(true, true, true), false);
check("pref-off", splitActive(false, false, true), false);
check("pref-off-narrow", splitActive(true, true, false), false);
check("no-panel", splitActive(true, false, false), false);
console.log("splitview OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("splitview OK", result.stdout)


class SplitViewWiringTest(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("main.split", SOURCE)
        self.assertIn('id="term-split"', SOURCE)
        self.assertIn('id="file-split"', SOURCE)
        self.assertIn("function syncChatVisibility", SOURCE)
        self.assertIn("function toggleSplitPref", SOURCE)
        self.assertIn("function fileOpen", SOURCE)
        self.assertIn('"baton-split"', SOURCE)
        self.assertIn('"ui:split"', SOURCE)
        self.assertIn('$("term-split").onclick = toggleSplitPref;', SOURCE)
        self.assertIn('$("file-split").onclick = toggleSplitPref;', SOURCE)
        self.assertIn("window.addEventListener(\"resize\", syncChatVisibility);", SOURCE)
        # 旧実装の名残（条件に関係なく会話を直接隠す）が残っていない。
        self.assertNotIn('$("log").style.display = show ? "none" : "";', SOURCE)

    def test_css(self):
        # 広い画面では左右分割。全幅の帯は上に、会話とパネルが1行に並ぶ。
        self.assertIn("main.split { flex-direction:row; flex-wrap:wrap; align-items:stretch; }", SOURCE)
        self.assertIn("main.split #log { flex:1 1 55%; min-height:0; }", SOURCE)
        self.assertIn("main.split #termbox, main.split #filebox { flex:1 1 45%; min-width:0; border-top:0; border-left:1px solid var(--line); }", SOURCE)
        # 狭幅ではボタンを出さない（排他切替のまま）。
        self.assertIn("#term-split, #file-split { display:none; }", SOURCE)

    def test_panel_toggles_use_sync(self):
        # パネルの開閉は syncChatVisibility に寄せる（分割の有無で会話の扱いが変わる）。
        for fn in ("toggleTerminal", "closeTerminal", "toggleFiles", "closeFiles"):
            idx = SOURCE.index("function " + fn + "(")
            block = SOURCE[idx:idx + 900]
            self.assertIn("syncChatVisibility()", block, fn)
        idx = SOURCE.index("async function openChatPath(")
        self.assertIn("syncChatVisibility()", SOURCE[idx:idx + 600])


if __name__ == "__main__":
    unittest.main()
