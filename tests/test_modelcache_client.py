import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- model info cache (shared, testable) ---"
END = "// --- /model info cache ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class ModelInfoEntryTest(unittest.TestCase):
    def test_ttls(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const cache = {};
const now = 1000000000000;
check("empty", modelInfoEntry(cache, "s1", now), null);
cache["s1"] = { ok: true, model: { id: "gpt" }, at: now };
check("fresh ok", modelInfoEntry(cache, "s1", now + 60 * 1000 - 1).model.id, "gpt");
check("expired ok", modelInfoEntry(cache, "s1", now + 60 * 1000 + 1), null);
cache["s2"] = { ok: false, model: { id: "old" }, at: now };
check("fresh fail", modelInfoEntry(cache, "s2", now + 5 * 60 * 1000 - 1), cache["s2"]);
check("expired fail", modelInfoEntry(cache, "s2", now + 5 * 60 * 1000 + 1), null);
console.log("modelinfo OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("modelinfo OK", result.stdout)


class ModelCacheWiringTest(unittest.TestCase):
    def test_current_model_uses_cache(self):
        self.assertIn("modelInfoEntry(modelInfoCache, sid, Date.now())", SOURCE)
        self.assertIn('modelInfoCache[sid] = { ok: true, model, at: Date.now() };', SOURCE)

    def test_failures_cached_and_keep_last_model(self):
        # 失敗は TTL で覚え、最後に知っているモデルは消さない。
        self.assertIn("ok: false, model, at: Date.now()", SOURCE)
        self.assertIn("const model = (prev && prev.model) || null;", SOURCE)

    def test_stale_value_is_served_while_refreshing(self):
        # 古い値は先に返し、裏で取り直す（取り直し完了で表示が更新される）。
        self.assertIn("refreshModelInfo(sid);", SOURCE)
        self.assertIn("return stale.model;", SOURCE)
        # 同じセッションの取り直しは1つにまとめる。
        self.assertIn("if (modelInfoInflight[sid])", SOURCE)

    def test_refresh_updates_open_session_display(self):
        self.assertIn("if (state.current && state.current.id === sid) syncComposerModel();", SOURCE)

    def test_reachable_session_drops_failure_cache(self):
        # 会話が取れたら失敗キャッシュを捨てて表示を取り直す（復帰後の古い表示対策）。
        self.assertIn("function noteModelInfoReachable(sid, nowMs)", SOURCE)
        # 停止中の pod へ取りに行かない（失敗の500が止まる）。
        self.assertIn("if (listed && listed.offline) {", SOURCE)
        idx = SOURCE.index("async function refreshModelInfo(sid)")
        block = SOURCE[idx:idx + 700]
        self.assertIn("return held ? held.model : null;", block)
        self.assertIn("noteModelInfoReachable(sid, Date.now());", SOURCE)
        # 直後の失敗で毎回取りに行かないよう 30 秒は待つ。
        self.assertIn("if (nowMs - entry.at < MODEL_INFO_RECHECK_MS) return;", SOURCE)

    def test_change_invalidates(self):
        # モデルを変えたら古い値を表示しない
        self.assertIn("delete modelInfoCache[state.current.id];", SOURCE)


if __name__ == "__main__":
    unittest.main()
