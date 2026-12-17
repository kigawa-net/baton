import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- row snippet (shared, testable) ---"
END = "// --- /row snippet ---"

STUBS = (
    "function cachedMessages(cache, sessionId) {\n"
    "  const entry = (cache && cache[sessionId]) || null;\n"
    "  if (entry && entry.sessionID && entry.sessionID !== sessionId) return null;\n"
    "  return entry;\n"
    "}\n"
)


@unittest.skipUnless(shutil.which("node"), "node is required")
class RowSnippetTest(unittest.TestCase):
    def test_snippet(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = STUBS + block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const entry = (sid, messages) => ({ sessionID: sid, messages });
const cache = {
  s1: entry("s1", [
    { role: "user", id: "m1", text: "" },
    { role: "assistant", id: "m2", text: "テスト完了しました\n次はデプロイです" },
  ]),
  s2: entry("s2", [{ role: "assistant", id: "m3", text: "x".repeat(60) }]),
  s3: entry("s3", [{ role: "assistant", id: "m4", text: "   " }]),
};
check("last-nonempty-trimmed", lastMessageSnippet(cache, "s1", 40), "テスト完了しました 次はデプロイです");
check("truncated", lastMessageSnippet(cache, "s2", 10), "xxxxxxxxxx…");
check("all-empty", lastMessageSnippet(cache, "s3", 40), "");
check("no-cache", lastMessageSnippet({}, "s9", 40), "");
check("cross-session-guard", lastMessageSnippet(cache, "other", 40), "");
check("question-role-skipped", lastMessageSnippet(
  { q: entry("q", [{ role: "question", id: "q1", text: "どれにしますか？" }] ) }, "q", 40), "");
console.log("snippet OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("snippet OK", result.stdout)


class RowSnippetWiringTest(unittest.TestCase):
    def test_wiring(self):
        # スイープ（select 58件=最頻）で開かなくても状況が分かるように、
        # 行の meta にキャッシュ済みの最終発言の要点を出す。
        self.assertIn('lastMessageSnippet(state.msgCache, session.id, 40)', SOURCE)
        self.assertIn('snippetEl.className = "snippet";', SOURCE)
        self.assertIn(".session .snippet { color:var(--fg); opacity:.75; }", SOURCE)
        self.assertIn('meta.appendChild(document.createTextNode(" · "));', SOURCE)


if __name__ == "__main__":
    unittest.main()
