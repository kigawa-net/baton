import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
TREE_START = "// --- session tree (shared, testable) ---"
TREE_END = "// --- /session tree ---"
ORDER_START = "// --- project order via drag & drop (shared, testable) ---"
ORDER_END = "// --- /project order ---"
PANEL_START = "// --- project panel (shared, testable) ---"
PANEL_END = "// --- /project panel ---"


def blocks():
    tree = SOURCE[SOURCE.index(TREE_START) + len(TREE_START):SOURCE.index(TREE_END)]
    order = SOURCE[SOURCE.index(ORDER_START) + len(ORDER_START):SOURCE.index(ORDER_END)]
    panel = SOURCE[SOURCE.index(PANEL_START) + len(PANEL_START):SOURCE.index(PANEL_END)]
    return tree + order + panel


@unittest.skipUnless(shutil.which("node"), "node is required")
class ProjectPanelTest(unittest.TestCase):
    def test_pure_helpers(self):
        script = blocks() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("up", projectOrderMove(["a", "b", "c"], "b", -1), ["b", "a", "c"]);
check("down", projectOrderMove(["a", "b", "c"], "b", 1), ["a", "c", "b"]);
check("top-up", projectOrderMove(["a", "b"], "a", -1), null);
check("bottom-down", projectOrderMove(["a", "b"], "b", 1), null);
check("unknown", projectOrderMove(["a", "b"], "z", 1), null);
check("noop", projectOrderMove(["a"], "a", 1), null);
const projects = [
  {id: "p1", name: "", directory: "/home/kigawa/dev/infra"},
  {id: "p2", name: "Web", directory: "/home/kigawa/dev/site"},
];
const sessions = [
  {id: "s1", projectID: "p1", directory: "/home/kigawa/dev/infra"},
  {id: "s2", projectID: "p9", directory: "/home/kigawa/dev/site"},
  {id: "s3", directory: "/tmp/foo"},
];
const groups = groupSessions(sessions, projects);
const rows = projectStatsRows(projects, groups, sessions);
check("rows", rows, [
  {id: "p1", name: "infra", directory: "/home/kigawa/dev/infra", count: 1},
  {id: "p2", name: "Web", directory: "/home/kigawa/dev/site", count: 1},
]);
// 同一ディレクトリの重複で束ねられた側も directory 一致で数える。
const dupProjects = [
  {id: "p1", name: "", directory: "/home/kigawa/dev/infra"},
  {id: "p9", name: "", directory: "/home/kigawa/dev/infra"},
];
const dupGroups = groupSessions(
  [{id: "s1", projectID: "p9", directory: "/home/kigawa/dev/infra"}],
  dupProjects, ["p9", "p1"]);
check("dup-counts", projectStatsRows(dupProjects, dupGroups,
  [{id: "s1", projectID: "p9", directory: "/home/kigawa/dev/infra"}]).map((r) => r.count), [1, 1]);
check("empty", projectStatsRows([], [], []), []);
console.log("panel OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("panel OK", result.stdout)


class ProjectPanelWiringTest(unittest.TestCase):
    def test_tab_and_handlers(self):
        self.assertIn('data-tab="projects"', SOURCE)
        self.assertIn('data-pane="projects"', SOURCE)
        self.assertIn("function loadProjectsPanel()", SOURCE)
        self.assertIn("function renderProjectsPanel()", SOURCE)
        self.assertIn("function moveProjectInPanel(id, delta)", SOURCE)
        self.assertIn("function resetProjectsOrder()", SOURCE)
        self.assertIn("function createProjectFromPanel()", SOURCE)
        self.assertIn('if (name === "projects") pending = loadProjectsPanel();', SOURCE)
        self.assertIn('$("projects-reload").onclick = loadProjectsPanel;', SOURCE)
        self.assertIn('$("projects-order-reset").onclick = resetProjectsOrder;', SOURCE)
        self.assertIn('$("cfg-newproject-create").onclick = createProjectFromPanel;', SOURCE)
        # 新規プロジェクトは存在しないディレクトリも作ってセッションを作成する。
        self.assertIn("createDirectory: true", SOURCE)

    def test_header_settings_button(self):
        # サイドバーのプロジェクト見出しに設定ボタンを出す。
        self.assertIn('setBtn.className = "pset";', SOURCE)
        self.assertIn("openProjectSettings(group.id);", SOURCE)
        self.assertIn("async function openProjectSettings(id)", SOURCE)
        self.assertIn('line.dataset.pid = row.id;', SOURCE)
        self.assertIn('#cfg-projects .prow[data-pid="', SOURCE)
        self.assertIn(".prow.flash", SOURCE)
        self.assertIn('"ui:project-settings": "プロジェクト設定"', SOURCE)
        # showConfigTab は読み込みの完了を返す（設定を開いて対象行へ飛ぶため）。
        idx = SOURCE.index("function showConfigTab(name)")
        block = SOURCE[idx:idx + 2500]
        self.assertIn("return pending;", block)

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_settings_opener_syntax(self):
        # DOM 依存のため実行はしないが、構文は node で確認する。
        start = SOURCE.index("async function openProjectSettings(id)")
        depth, i = 0, SOURCE.index("{", start)
        while True:
            ch = SOURCE[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        code = "const document = null, $ = () => null;\n" + SOURCE[start:i + 1]
        script = (
            "const vm = require('vm');\n"
            "new vm.Script(%s);\nconsole.log('opener OK');\n" % repr(code)
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("opener OK", result.stdout)

    def test_tree_reorder_buttons(self):
        # サイドバーの見出しから直接並び替え（ドラッグ不可の端末・キーボード用）。
        self.assertIn("async function moveProjectFromTree(id, delta, which)", SOURCE)
        self.assertIn('upBtn.className = "pmove pmove-up";', SOURCE)
        self.assertIn('downBtn.className = "pmove pmove-down";', SOURCE)
        self.assertIn("moveProjectFromTree(group.id, -1,", SOURCE)
        self.assertIn("moveProjectFromTree(group.id, 1,", SOURCE)
        self.assertIn('"ui:project-move"', SOURCE)
        self.assertIn('event.key === "ArrowUp" && header.draggable', SOURCE)
        self.assertIn('event.key === "ArrowDown" && header.draggable', SOURCE)
        self.assertIn(".treenode .pmove:disabled", SOURCE)
        # 保存の成否を呼び出し元に返す（サイドバーは設定パネルを開かず失敗に気づけない）。
        self.assertIn("if (!next) return null;", SOURCE)
        self.assertIn("ok === false", SOURCE)
        self.assertIn("プロジェクトの順番を保存できませんでした", SOURCE)
        # 並び替え可能な見出しはツールチップでドラッグ操作を示す。
        self.assertIn("const movable =", SOURCE)
        self.assertIn("ドラッグで並び替え・クリックで折りたたみ/展開", SOURCE)
        # ドラッグ中はカーソルの上下で挿入位置の線を出す。
        self.assertIn(".treenode.drop-before", SOURCE)
        self.assertIn(".treenode.drop-after", SOURCE)
        self.assertIn('header.classList.toggle("drop-after", after);', SOURCE)
        self.assertIn('header.classList.toggle("drop-before", !after);', SOURCE)

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_tree_mover_syntax(self):
        # DOM 依存のため実行はしないが、構文は node で確認する。
        start = SOURCE.index("async function moveProjectFromTree(id, delta, which)")
        depth, i = 0, SOURCE.index("{", start)
        while True:
            ch = SOURCE[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        code = "const document = null, $ = () => null;\n" + SOURCE[start:i + 1]
        script = (
            "const vm = require('vm');\n"
            "new vm.Script(%s);\nconsole.log('mover OK');\n" % repr(code)
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("mover OK", result.stdout)

    def test_tree_title_does_not_push_buttons(self):
        # 長いプロジェクト名でもタイトル側が縮み、↑↓・⚙ボタンが押し出されない。
        self.assertIn(
            ".treenode .t { font-size:13px; font-weight:600; white-space:nowrap; "
            "overflow:hidden; text-overflow:ellipsis; min-width:0; }",
            SOURCE)


if __name__ == "__main__":
    unittest.main()
