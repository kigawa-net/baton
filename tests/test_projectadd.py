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
    def _run(self, calls, stored=""):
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
const document = { getElementById(id) { return mk(id); } };
function setTimeout(fn) { fn(); }
const answer = [];
''' + body + r'''
''' + calls + r'''
console.log(JSON.stringify(answer));
'''
        script = script.replace('STORED', '"' + stored + '"')
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        import json
        return json.loads(result.stdout)

    def test_preset_directory(self):
        out = self._run("openCreateModal('/repo/proj'); answer.push($('new-dir').value, newUI.dir, $('new-title').focused);", "/old")
        self.assertEqual(out, ["/repo/proj", "/repo/proj", True])

    def test_no_argument_keeps_stored_dir(self):
        out = self._run("openCreateModal(); answer.push($('new-dir').value);", "/old")
        self.assertEqual(out, ["/old"])

    def test_empty_argument_keeps_existing_value(self):
        out = self._run("openCreateModal('/first'); openCreateModal(''); answer.push($('new-dir').value);", "/old")
        self.assertEqual(out, ["/first"])


if __name__ == "__main__":
    unittest.main()
