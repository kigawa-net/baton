import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- double-submit guard (shared, testable) ---"
END = "// --- /double-submit guard ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class LockButtonTest(unittest.TestCase):
    def test_lock_unlock(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
const b = { disabled: false, textContent: "作成" };
const unlock = lockButton(b, "作成中…");
check("locked", [b.disabled, b.textContent], [true, "作成中…"]);
check("double-returns-null", lockButton(b, "作成中…"), null);
check("unlock-fn", typeof unlock, "function");
unlock();
check("restored", [b.disabled, b.textContent], [false, "作成"]);
check("null-button", lockButton(null, "作成中…"), null);
const d = { disabled: true, textContent: "作成" };
check("already-disabled", lockButton(d, "作成中…"), null);
const n = { disabled: false, textContent: "送信 ↵" };
const unlock2 = lockButton(n);
check("no-label-kept", n.textContent, "送信 ↵");
unlock2();
check("no-label-restored", [n.disabled, n.textContent], [false, "送信 ↵"]);
console.log("lockbutton OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("lockbutton OK", result.stdout)


class DoubleSubmitWiringTest(unittest.TestCase):
    def test_wiring(self):
        self.assertIn('lockButton($("create"), "作成中…")', SOURCE)
        self.assertIn('lockButton($("rewind-commit"), "巻き戻し中…")', SOURCE)
        self.assertIn('lockButton($("cfg-newproject-create"), "作成中…")', SOURCE)
        # ガードに弾かれたら何もしない（コメント行を除く完全一致で数える）。
        code_lines = [line.strip() for line in SOURCE.splitlines()]
        # 接続先の保存・Pod作成ボタンも同じガードを使う（2 + 2）。
        # シークレットの取得・削除・保存・追加も同じガードを使う（+ 4）。
        # 登録リクエストの承認・却下も同じガードを使う（+ 2。チャット上部の分も + 2）。
        # main から pod への移行ボタンも同じガードを使う（+ 1。v0.10.420）。
        # 巻き戻しの確定（rewind-commit）も同じガードを使う（+ 1。v0.10.463 で復帰）。
        # 会話クリア（clear-chat）も同じガードを使う（+ 1。v0.10.508）。
        self.assertEqual(code_lines.count("if (!unlock) return;"), 15)


if __name__ == "__main__":
    unittest.main()
