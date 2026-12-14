import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- log find (shared, testable) ---"
END = "// --- /log find ---"


def block():
    return SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]


@unittest.skipUnless(shutil.which("node"), "node is required")
class LogFindTest(unittest.TestCase):
    def test_pure_helpers(self):
        script = block() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("empty", findMessageHits([], "x"), []);
check("blank", findMessageHits([{text: "hello"}], "  "), []);
check("basic", findMessageHits([{text: "hello"}, {text: "world"}], "o"), [0, 1]);
check("case", findMessageHits([{text: "Hello"}], "hello"), [0]);
check("ja", findMessageHits([{text: "認証エラーが出た"}], "認証"), [0]);
check("header", findMessageHits([{header: "usage limit", text: ""}], "LIMIT"), [0]);
check("miss", findMessageHits([{text: "abc"}], "z"), []);
check("nulls", findMessageHits([null, {}, {text: null}], "x"), []);
console.log("logfind OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("logfind OK", result.stdout)


class LogFindWiringTest(unittest.TestCase):
    def test_wiring(self):
        # ヘッダーの 🔍 と検索バー、移動・展開・強調の一通り。
        self.assertIn('id="find-open"', SOURCE)
        self.assertIn('id="findbar"', SOURCE)
        self.assertIn('id="find-input"', SOURCE)
        self.assertIn('id="find-count"', SOURCE)
        self.assertIn('id="find-prev"', SOURCE)
        self.assertIn('id="find-next"', SOURCE)
        self.assertIn('id="find-close"', SOURCE)
        self.assertIn("function openFind()", SOURCE)
        self.assertIn("function closeFind()", SOURCE)
        self.assertIn("function moveFind(delta)", SOURCE)
        self.assertIn("function ensureMessageRendered(idx)", SOURCE)
        self.assertIn("function flashMessage(message)", SOURCE)
        self.assertIn("function maybeRefreshFind()", SOURCE)
        # 会話が隠れている（ファイル・ターミナル）間は検索バーも隠す。
        self.assertIn("const findState = {pos: 0, open: false};", SOURCE)
        self.assertIn("function syncFindbar()", SOURCE)
        self.assertIn("MutationObserver", SOURCE)
        # Ctrl/⌘+F は会話内検索を開く（会話が開いているときのみ）。
        self.assertIn('String(event.key).toLowerCase() === "f"', SOURCE)
        self.assertIn("if (state.current && logVisible()) {", SOURCE)
        # Esc は入力欄の外にフォーカスがあっても閉じる。
        self.assertIn('if (event.key === "Escape" && findState.open) {', SOURCE)
        self.assertIn('closest("#findbar")', SOURCE)
        # 会話が無いときは 🔍 を押せない／切り替え時は先頭から探し直す。
        self.assertIn('"inbox", "remove", "send", "stop", "find-open"]', SOURCE)
        self.assertIn("if (findState.open) refreshFind(true);", SOURCE)
        # 本文を選択したまま開いたら、その語で検索を始める。
        self.assertIn("function findSelectionText()", SOURCE)
        self.assertIn("const picked = findSelectionText();", SOURCE)
        self.assertIn('$("find-open").onclick = openFind;', SOURCE)
        self.assertIn("maybeRefreshFind();", SOURCE)
        self.assertIn('"ui:find"', SOURCE)
        self.assertIn("#log .flash", SOURCE)


if __name__ == "__main__":
    unittest.main()
