import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
BLOCK_START = "// --- render skip (shared, testable) ---"
BLOCK_END = "// --- /render skip ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class CachedMessagesGuardTest(unittest.TestCase):
    def test_cache_entry_of_another_session_is_not_used(self):
        block = SOURCE[SOURCE.index(BLOCK_START) + len(BLOCK_START):SOURCE.index(BLOCK_END)]
        script = "const DEFAULT_MESSAGE_LIMIT = 200;\n" + block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const cache = {
  ok: {sessionID: "ok", messages: [{id: "m1"}]},
  wrong: {sessionID: "other", messages: [{id: "m2"}]},
  legacy: {messages: [{id: "m3"}]},
};
check("hit", cachedMessages(cache, "ok").messages[0].id, "m1");
check("mismatch", cachedMessages(cache, "wrong"), null);
check("legacy", cachedMessages(cache, "legacy").messages[0].id, "m3");
check("miss", cachedMessages(cache, "none"), null);
console.log("ok");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class SwitchWithoutCacheTest(unittest.TestCase):
    def test_clears_previous_conversation(self):
        # 切替時に前のセッションの会話を残すと、選んだはずのセッションの内容に見える。
        self.assertIn("function clearLogBody()", SOURCE)
        self.assertIn(
            "  if (cached) renderMessages(cached.messages || []);\n"
            "  else {\n"
            "    // 前のセッションの会話は残さず、空にしてから読み込む。\n"
            "    clearLogBody();",
            SOURCE)
        self.assertIn('showLogPlaceholder("会話を読み込み中…", "loading");', SOURCE)

    def test_failure_shows_retry_instead_of_old_conversation(self):
        # 読み込みに失敗したときも前の会話を残さず、その場で読み直せるようにする。
        self.assertIn("if (state.current && state.current.id === id) showLogRetry(id);", SOURCE)
        self.assertIn("function showLogRetry(sessionId)", SOURCE)
        self.assertIn("会話を読み込めませんでした", SOURCE)
        self.assertIn("再読み込み", SOURCE)

    def test_stale_renders_are_skipped(self):
        # 表示中の内容が別セッションのものなら、再描画で載せ直さない。
        self.assertIn("function currentMessagesReady()", SOURCE)
        self.assertIn("if (!currentMessagesReady()) return;", SOURCE)
        self.assertIn("if (changed && currentMessagesReady()) renderMessages(state.lastMessages);", SOURCE)
        self.assertIn("if (currentMessagesReady()) renderMessages(state.lastMessages);", SOURCE)
        self.assertNotIn("if (state.current && state.lastMessages) renderMessages(state.lastMessages);", SOURCE)
        self.assertNotIn("if (changed) renderMessages(state.lastMessages);", SOURCE)

    def test_render_remembers_session(self):
        self.assertIn("state.messagesFor = state.current ? state.current.id : null;", SOURCE)
        self.assertIn("state.messagesFor = null;", SOURCE)
        self.assertIn("sessionID: sid,", SOURCE)

    def test_fork_surfaces_missing_session(self):
        # フォークが一覧に載る前に開こうとしても、黙って元の会話を残さない。
        self.assertIn("async function openFork(data, wasActive)", SOURCE)
        self.assertIn("if (!session) return false;", SOURCE)
        self.assertIn("開けませんでした", SOURCE)


if __name__ == "__main__":
    unittest.main()
