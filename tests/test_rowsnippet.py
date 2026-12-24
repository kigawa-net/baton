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
check("from-messages", snippetFromMessages([
  { role: "assistant", id: "m1", text: "最初" },
  { role: "assistant", id: "m2", text: "最後  \n の要点" },
], 40), "最後 の要点");

// 12件の会話キャッシュから消えても、行の要点は別に残す（最大件数で古い順に落とす）。
const st1 = snippetStorePut({}, "s1", "hello");
check("store-add", st1, {s1: "hello"});
check("store-same", snippetStorePut(st1, "s1", "hello") === st1, true);
const st2 = snippetStorePut(st1, "s2", "two", 2);
const st3 = snippetStorePut(st2, "s3", "three", 2);
check("store-cap", Object.keys(st3).sort(), ["s2", "s3"]);
check("store-drop", st3.s1, undefined);
const st4 = snippetStorePut(st3, "s3", "");
check("store-clear", st4, {s2: "two"});
check("store-noop-clear", snippetStorePut(st4, "zz", "") === st4, true);
function storeWith(value) {
  const writes = {};
  return {
    reads: value,
    writes,
    getItem: () => value,
    setItem: (key, val) => { writes[key] = val; },
  };
}
check("load-empty", loadSnippetStore(storeWith(null)), {});
check("load-bad", loadSnippetStore(storeWith("{bad")), {});
check("load-array", loadSnippetStore(storeWith("[1]")), {});
check("load-valid", loadSnippetStore(storeWith(JSON.stringify({s1: "A", s2: "", s3: 5}))), {s1: "A"});
const mock = storeWith(null);
saveSnippetStore(mock, {s1: "A"});
check("save-key", Object.keys(mock.writes), ["baton-snippets"]);
check("save-json", JSON.parse(mock.writes["baton-snippets"]), {s1: "A"});
// rememberSnippet: 変わったときだけ state と storage を更新する。
const st = { snippets: {} };
globalThis.state = st;
globalThis.localStorage = storeWith(null);
const msg = [{ role: "assistant", id: "m1", text: "要点です" }];
check("remember-add", rememberSnippet("s1", msg), true);
check("remember-state", st.snippets, {s1: "要点です"});
check("remember-saved", JSON.parse(localStorage.writes["baton-snippets"]), {s1: "要点です"});
check("remember-same", rememberSnippet("s1", msg), false);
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
        self.assertIn("((state.snippets && state.snippets[session.id]) || \"\")", SOURCE)
        self.assertIn('const SNIPPET_STORE_KEY = "baton-snippets";', SOURCE)
        self.assertIn("state.snippets = loadSnippetStore(localStorage);", SOURCE)
        self.assertIn("state.snippets = nextSnippets;", SOURCE)
        self.assertIn("saveSnippetStore(localStorage, state.snippets);", SOURCE)
        # 停止中セッションの先出し（fast）でも要点を残し、末尾を次の表示に使う（v0.10.532）。
        self.assertIn("rememberSnippet(sid, tail.messages || [])", SOURCE)
        self.assertIn("rememberSnippet(sid, data.messages || [])", SOURCE)
        idx = SOURCE.index("if (opts && opts.fast)")
        block = SOURCE[idx:idx + 2200]
        self.assertIn("cacheMessages(state.msgCache, sid, {", block)
        self.assertIn("if (snippetChanged) renderSessions();", block)
        self.assertIn("hideRunning, snippets) {", SOURCE)
        self.assertIn("hideRunning, state.snippets);", SOURCE)
        self.assertIn('snippetEl.className = "snippet";', SOURCE)
        self.assertIn(".session .snippet { color:var(--fg); opacity:.75; }", SOURCE)
        self.assertIn('meta.appendChild(document.createTextNode(" · "));', SOURCE)


if __name__ == "__main__":
    unittest.main()
