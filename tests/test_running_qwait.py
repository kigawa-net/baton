import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


@unittest.skipUnless(shutil.which("node"), "node is required")
class RunningQWaitTest(unittest.TestCase):
    def test_question_wait_is_not_active(self):
        # hasPendingQuestion〜setPendingQ と isActiveNow を実コードから抜き出す。
        hq_start = SOURCE.index("function hasPendingQuestion(messages) {")
        hq_end = SOURCE.index("// --- /unread ---")
        active_start = SOURCE.index("function isActiveNow(session) {")
        active_end = SOURCE.index("function syncMenuBadge()")
        script = (
            "const state = {current: null, pendingQ: {}, pendingQVer: 0, messageRunning: false};\n"
            + SOURCE[hq_start:hq_end]
            + SOURCE[active_start:active_end]
            + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
// 回答待ちが無ければ従来通り active が勝つ
check("active-plain", isActiveNow({id: "a", active: true}), true);
// 回答待ちのセッションは active でも停止扱い
state.pendingQ = {a: {pending: true, at: Date.now(), updated: 1}};
check("active-qwait", isActiveNow({id: "a", active: true}), false);
// 回答待ちでない別セッションには影響しない
check("active-other", isActiveNow({id: "b", active: true}), true);
// 古いエントリ（15分超）は無効なので実行中のまま
state.pendingQ = {a: {pending: true, at: Date.now() - 16 * 60 * 1000, updated: 1}};
check("active-stale", isActiveNow({id: "a", active: true}), true);
// pending=false の明示エントリは実行中のまま
state.pendingQ = {a: {pending: false, at: Date.now(), updated: 1}};
check("active-nopending", isActiveNow({id: "a", active: true}), true);
// 開いているセッションの messageRunning フォールバックも回答待ちでは抑止
state.current = {id: "c"};
state.messageRunning = true;
state.pendingQ = {c: {pending: true, at: Date.now(), updated: 1}};
check("fallback-qwait", isActiveNow({id: "c"}), false);
console.log("runningqwait OK");
'''
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("runningqwait OK", result.stdout)

    def test_banner_suppressed_on_pending(self):
        # renderMessages と loadMessages が質問待ちで実行中バナーを出さないこと。
        # （終了後の記録バーも同じガードの中で出す。質問待ちは質問を優先する）
        self.assertIn(
            "if (state.current && !hasPendingQuestion(messages)) {",
            SOURCE,
        )
        self.assertIn(
            "if (isActiveNow(state.current)) items.push({key: \"__running\", sig: \"run\", done: false});",
            SOURCE,
        )
        self.assertIn("const pendingNow = hasPendingQuestion(data.messages);", SOURCE)


if __name__ == "__main__":
    unittest.main()
