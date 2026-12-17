import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- error resend guard (shared, testable) ---"
END = "// --- /error resend guard ---"


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    )
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ErrorResentGuardTest(unittest.TestCase):
    def test_error_resent_after(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
const user = (text, extra) => Object.assign({role: "user", text}, extra || {});
const error = () => ({role: "error", text: "失敗しました"});
const reply = () => ({role: "assistant", text: "できました"});

// 自動再送（autoResend 付きのユーザー発言）が後にある → 再送済み。
{
  const list = [user("続けて"), error(), user("続けて", {autoResend: {to: "p2/m2"}}), reply()];
  check("autoresend", errorResentAfter(list, 1), true);
}
// 自動再送の注記が無くても、同じ本文が後で送られている → 再送済み。
{
  const list = [user("調べて"), error(), user("調べて"), reply()];
  check("same-text", errorResentAfter(list, 1), true);
}
// 空白の違いだけの同じ本文も同じとみなす。
{
  const list = [user("調べて"), error(), user("  調べて  ")];
  check("trimmed", errorResentAfter(list, 1), true);
}
// 後に別の本文しか無い → まだ再送していない（ボタンを出す）。
{
  const list = [user("調べて"), error(), user("つぎはこれ"), reply()];
  check("different-text", errorResentAfter(list, 1), false);
}
// エラーの後に何も無い → ボタンを出す。
{
  const list = [user("調べて"), error()];
  check("nothing-after", errorResentAfter(list, 1), false);
}
// 直前のユーザー発言が無い（本文が空）→ ガードしない。
{
  const list = [{role: "user", text: "  "}, error(), user("調べて")];
  check("no-preceding-text", errorResentAfter(list, 1), false);
}
// より前のエラーの直前の本文が、後ろの自動再送と違えば出す。
{
  const list = [user("A"), error(), user("B"), error()];
  check("older-error-keeps-button", errorResentAfter(list, 1), false);
  check("last-error-guarded", errorResentAfter(list, 3), false);
}
console.log("error-resent-guard OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("error-resent-guard OK", result.stdout)


class ErrorResentGuardWiringTest(unittest.TestCase):
    def test_wiring(self):
        # 描画: エラーに resent を計算して渡し、再送済みならボタンの代わりに注記。
        self.assertIn("errorResentAfter(messages, mi)", SOURCE)
        self.assertIn("buildDiv(item.message, item.qgroup, item.resent)", SOURCE)
        self.assertIn("message.retryable && resent", SOURCE)
        self.assertIn("この内容は後で送られています（再送済み）", SOURCE)
        # 差分更新: resent が変わったら要素を作り直す（sig に含める）。
        self.assertIn("msgDivSig(message, qgroup, resent)", SOURCE)
        self.assertIn('return (resent ? "resent:1\\n" : "")', SOURCE)
        # 再送実行側も二重に送らない（描画だけに頼らない）。
        self.assertIn("errorResentAfter(list, idx)", SOURCE)
        self.assertIn("このエラーの内容は後で送られています（再送すると二重になります）", SOURCE)
        # 再送にも pendingId を付ける（応答が届かなかった再送の送り直しをまとめる）。
        self.assertIn('payload.pendingId = errorMsg.id', SOURCE)


if __name__ == "__main__":
    unittest.main()
