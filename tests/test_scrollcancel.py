import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

START = "function cancelPendingScroll() {"
END = "\n}\n"


@unittest.skipUnless(shutil.which("node"), "node is required")
class ScrollCancelTest(unittest.TestCase):
    def test_cancel_pending_scroll(self):
        block = SOURCE[SOURCE.index(START):SOURCE.index(START) + 2000]
        block = block[:block.index(END) + len(END)]
        script = "const state = {restoreScrollFor: null, jumpToBottom: false};\n" + block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
// 保留が無ければ何もしない
check("none", cancelPendingScroll(), false);
// 復元指示を取り消す
state.restoreScrollFor = "s1";
state.jumpToBottom = false;
check("restore", cancelPendingScroll(), true);
check("restore-cleared", state.restoreScrollFor, null);
// 最下部指示を取り消す
state.restoreScrollFor = null;
state.jumpToBottom = true;
check("jump", cancelPendingScroll(), true);
check("jump-cleared", state.jumpToBottom, false);
// 両方あっても一度で消える
state.restoreScrollFor = "s1";
state.jumpToBottom = true;
check("both", cancelPendingScroll(), true);
check("both-restore", state.restoreScrollFor, null);
check("both-jump", state.jumpToBottom, false);
console.log("scrollcancel OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("scrollcancel OK", result.stdout)

    def test_wiring(self):
        # スクロール時は反響判定つきで記録し、操作なら保留指示を取り消す。
        self.assertIn(
            '$("log").addEventListener("scroll", () => { updateLogBottomBtn(); noteLogScroll($("log").scrollTop); });',
            SOURCE,
        )
        # プログラム的な移動の直後は反響として覚える（復元・追従・初回復元・以前の表示）。
        self.assertIn("state.expectTop = restoreTo;", SOURCE)
        self.assertIn("state.expectTop = log.scrollTop;", SOURCE)
        # 「一番下へ」は自発操作なので保留指示を取り消してから移動する。
        self.assertIn("cancelPendingScroll();", SOURCE)
        # 「以前の発言を表示」は自前で補正するので renderMessages 側のアンカーは付けない。
        self.assertIn("renderMessages(state.lastMessages, {anchor: false});", SOURCE)


ANCHOR_START = "function anchorAdjust(rowTop, containerTop, offset) {"
ANCHOR_END = "// --- /render skip ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class LogAnchorTest(unittest.TestCase):
    def test_anchor_keep(self):
        block = SOURCE[SOURCE.index(ANCHOR_START):SOURCE.index(ANCHOR_END)]
        script = block + r'''
function mkEl(key, top, bottom) {
  return { dataset: { mk: key }, getBoundingClientRect: () => ({ top, bottom }) };
}
function mkBox(scrollTop, boxTop, els) {
  return { scrollTop, _top: boxTop, _els: els,
    getBoundingClientRect: function () { return { top: this._top }; },
    querySelectorAll: function () { return this._els; } };
}
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
// 上端に見えている最初の発言を基準にする（__running は除く）
const box = mkBox(5000, 100, [
  mkEl("__older", 0, 90),
  mkEl("user:m1:", 90, 200),
  mkEl("assistant:m2:", 200, 900),
  mkEl("__running", 900, 950),
]);
const a = logAnchor(box);
check("key", a.key, "user:m1:");
check("offset", a.offset, -10);
// 適用で同じ位置に戻る（上が 300px 伸びたら 300 ずらす）
const box2 = mkBox(5000, 100, [
  mkEl("__older", 0, 90),
  mkEl("user:m1:", 390, 500),
  mkEl("assistant:m2:", 500, 1200),
]);
check("apply", applyLogAnchor(box2, a, 5000), true);
check("adjusted", box2.scrollTop, 5300);
// 基準が窓から外れたら px を保つ（下側の縮小による詰めを戻す）
const box3 = mkBox(9400, 100, [mkEl("assistant:m9:", 200, 900)]);
check("fallback", applyLogAnchor(box3, { key: "gone", offset: 0 }, 9500), false);
check("kept", box3.scrollTop, 9500);
// 箱が無ければ何もしない
check("nobox", applyLogAnchor(null, a, 1), false);
check("nullbox", logAnchor(null), null);
console.log("loganchor OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("loganchor OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
