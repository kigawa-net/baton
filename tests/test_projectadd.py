import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "function openCreateModal(dir) {"
END = "// --- new session directory browser (shared, testable) ---"


class ProjectAddButtonWiringTest(unittest.TestCase):
    def test_header_has_add_button(self):
        # プロジェクト見出しの「＋」が、そのディレクトリを引き継いで作成画面を開くこと。
        self.assertIn('className = "padd"', SOURCE)
        self.assertIn('addBtn.textContent = "＋"', SOURCE)
        self.assertIn("このプロジェクトにセッションを作成", SOURCE)
        self.assertIn("openCreateModal(group.directory", SOURCE)
        self.assertIn("ui:session-create", SOURCE)
        block = SOURCE[SOURCE.index(".treenode .padd") : SOURCE.index(".treenode .pbadge")]
        self.assertIn("color", block)


@unittest.skipUnless(shutil.which("node"), "node is required")
class OpenCreateModalPresetTest(unittest.TestCase):
    def _run(self, calls, stored="", current=None):
        body = SOURCE[SOURCE.index(START):SOURCE.index(END)]
        script = r'''
const els = {};
function mk(id) {
  return {
    id: id, value: "", focused: false,
    focus() { this.focused = true; },
  };
}
function $(id) { if (!els[id]) els[id] = mk(id); return els[id]; }
function moveNormalize(value) { return String(value || "").replace(/\/+$/, ""); }
function newDefaultDir() { return "/default"; }
function syncNewProjectOptions() {}
function syncNewBackendOptions() {}
function updateNewBackendNote() {}
function refreshBackends() { return Promise.resolve(); }
const loaded = [];
function loadNewDir(dir) { loaded.push(dir); }
const newUI = { dir: "", seq: 0 };
const localStorage = { getItem(key) { return key === "baton-dir" ? STORED : null; } };
const state = { current: CURRENT };
const document = { getElementById(id) { return mk(id); } };
function setTimeout(fn) { fn(); }
const answer = [];
''' + body + r'''
''' + calls + r'''
console.log(JSON.stringify(answer));
'''
        script = script.replace('STORED', '"' + stored + '"')
        cur = ("null" if current is None
               else '{ directory: "' + current + '" }')
        script = script.replace('CURRENT', cur)
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        import json
        return json.loads(result.stdout)

    def test_preset_directory(self):
        out = self._run("openCreateModal('/repo/proj'); answer.push($('new-dir').value, newUI.dir, $('new-title').focused);", "/old")
        self.assertEqual(out, ["/repo/proj", "/repo/proj", True])

    def test_no_argument_uses_current_session_dir(self):
        # 明示が無いときは「今開いているセッションのプロジェクト」を既定にする
        # （作成の75%は send/選択の直後。前回の入力値より今のプロジェクトが適切）。
        out = self._run("openCreateModal(); answer.push($('new-dir').value);", "/old", current="/cur")
        self.assertEqual(out, ["/cur"])

    def test_no_argument_falls_back_to_stored_dir(self):
        # セッションを開いていないときは従来どおり保存値（既定ディレクトリ）。
        out = self._run("openCreateModal(); answer.push($('new-dir').value);", "/old")
        self.assertEqual(out, ["/old"])

    def test_empty_argument_follows_current_session(self):
        # 引数なしと空文字は同じ（プロジェクトの「＋」だけが明示プリセット）。
        out = self._run("openCreateModal('/first'); openCreateModal(''); answer.push($('new-dir').value);", "/old", current="/cur")
        self.assertEqual(out, ["/cur"])

    def test_explicit_preset_wins_over_current(self):
        out = self._run("openCreateModal('/repo/proj'); answer.push($('new-dir').value);", "/old", current="/cur")
        self.assertEqual(out, ["/repo/proj"])

    def test_subdirectory_list_is_collapsed_by_default(self):
        # 作成の97.6%は既定のディレクトリのまま。一覧は閉じておき、必要時だけ開く。
        self.assertIn('id="new-list-box"', SOURCE)
        self.assertIn("<summary>サブディレクトリから選ぶ</summary>", SOURCE)
        idx = SOURCE.index("async function openCreateModal") if "async function openCreateModal" in SOURCE else SOURCE.index("function openCreateModal(dir) {")
        block = SOURCE[idx:idx + 1800]
        self.assertIn("setNewListOpen(false);", block)
        self.assertIn("function setNewListOpen(open)", SOURCE)
        self.assertIn('document.getElementById("new-list-box")', SOURCE)
        for action in ['$("new-up").onclick', '$("new-browse").onclick',
                       '$("new-project").addEventListener']:
            pos = SOURCE.index(action)
            self.assertIn("setNewListOpen(true);", SOURCE[pos:pos + 500])


if __name__ == "__main__":
    unittest.main()


class CreatePrefillTelemetryTest(unittest.TestCase):
    def test_prefill_is_stored_on_open(self):
        # 既定を覚えておき、送信時に「自分で変えたか」を測れるようにする。
        self.assertIn("newUI.prefill = start;", SOURCE)
        self.assertIn("const newUI = { dir: \"\", seq: 0, prefill: \"\" };", SOURCE)

    def test_changed_dir_is_recorded(self):
        idx = SOURCE.index("async function createSession()")
        block = SOURCE[idx:idx + 900]
        self.assertIn('moveNormalize(directory) !== (newUI.prefill || "")', block)
        self.assertIn('usageRecord(localStorage, "ui:create-dir-changed");', block)
        self.assertIn('"ui:create-dir-changed": "作成時にディレクトリ変更"', SOURCE)
