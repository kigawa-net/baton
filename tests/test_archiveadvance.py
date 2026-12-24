import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- archive next pick (shared, testable) ---"
END = "// --- /archive next pick ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class PickNextTest(unittest.TestCase):
    def test_pick_next_after_archive(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const s = (id, dir, updated, archived, offline) => ({
  id, directory: dir, updated, archived: !!archived, offline: !!offline,
});
const pool = [
  s("a", "/p1", 100),
  s("b", "/p1", 300),
  s("c", "/p1", 200, true),      // アーカイブ済みは候補外
  s("d", "/p2", 400),
  s("e", "/p1", 350, false, true), // 停止中 pod のセッションは候補外（開くと pod が起きる）
];
check("same-project-newest", pickNextAfterArchive(pool, "x", "/p1").id, "b");
check("global-newest", pickNextAfterArchive(pool, "x", "/other").id, "d");
check("offline-excluded", pickNextAfterArchive(pool, "b", "/p1").id, "a");
// 自分を除外した後、同じプロジェクトが無ければ全体の最新（b）。
check("excludes-self", pickNextAfterArchive(pool, "d", "/p2").id, "b");
check("all-excluded", pickNextAfterArchive(pool.filter((x) => x.id !== "b"), "b", "/p2").id, "d");
check("empty", pickNextAfterArchive([], "x", "/p1"), null);
console.log("picknext OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("picknext OK", result.stdout)


class ArchiveAdvanceWiringTest(unittest.TestCase):
    def test_wiring(self):
        # アーカイブで一覧から消えたときは次のセッションを開く（アーカイブ直後に
        # 別セッションを選ぶ流れが最多: 利用統計12/19）。
        idx = SOURCE.index("async function toggleArchive(target, button)")
        block = SOURCE[idx:SOURCE.index("async function removeSession()", idx)]
        self.assertIn("pickNextAfterArchive(all, id, dir)", block)
        self.assertIn("await selectSession(next.id);", block)
        # 復元時（一覧に残る）は従来どおり選択し直すだけ。
        self.assertIn("await selectSession(id);", block)
        # 自動で次を開くと selectSession がステータスを消すので、結果の一言を戻す（v0.10.538）。
        self.assertIn("const keepNote = () => { if (!statusText()) setStatus(note); };", block)
        self.assertIn("if (next) await selectSession(next.id);\n      else clearSelection();\n      keepNote();", block)
        self.assertIn("await selectSession(id);\n      keepNote();", block)


if __name__ == "__main__":
    unittest.main()
