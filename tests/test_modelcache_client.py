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
check("fresh ok", modelInfoEntry(cache, "s1", now + 5 * 60 * 1000 - 1).model.id, "gpt");
check("expired ok", modelInfoEntry(cache, "s1", now + 5 * 60 * 1000 + 1), null);
cache["s2"] = { ok: false, model: null, at: now };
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

    def test_failures_cached_with_short_ttl(self):
        self.assertIn("ok: false, model: (fresh && fresh.model) || null", SOURCE)

    def test_change_invalidates(self):
        # モデルを変えたら古い値を表示しない
        self.assertIn("delete modelInfoCache[state.current.id];", SOURCE)


if __name__ == "__main__":
    unittest.main()
