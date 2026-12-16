import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FileAttachWiringTest(unittest.TestCase):
    def test_button(self):
        self.assertIn('<button id="file-attach" class="secondary" title="いま開いているファイルを送信欄の添付に追加">添付に追加</button>', SOURCE)
        self.assertIn('$("file-attach").onclick = () => {', SOURCE)
        self.assertIn('usageRecord(localStorage, "ui:file-attach");', SOURCE)
        self.assertIn('"ui:file-attach": "添付に追加"', SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class FileAttachRuntimeTest(unittest.TestCase):
    def test_append_path_without_duplicates(self):
        import re
        m = re.search(r'\$\(\"file-attach\"\)\.onclick = \(\) => \{[\s\S]*?\n\};\n', SOURCE)
        assert m, "handler"
        handler = m.group(0)
        script = r'''
const els = { files: { value: "" } };
const localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
const statuses = [];
function $(id) { return els[id] || els.files; }
function fileStatus(t) { statuses.push(t); }
function renderAttachTags() {}
function usageRecord() {}
function usageRecordServer() {}
const fileUI = { file: "/tmp/a.txt" };
''' + handler + r'''
function check(name, cond) {
  if (!cond) { console.error(name + " failed: " + JSON.stringify(statuses)); process.exit(1); }
}
$("file-attach").onclick();
check("added", els.files.value === "/tmp/a.txt");
$("file-attach").onclick();
check("no-duplicate", els.files.value === "/tmp/a.txt" && statuses[statuses.length - 1].includes("すでに添付"));
els.files.value = "/tmp/b.txt\n";
fileUI.file = "/tmp/c.txt";
$("file-attach").onclick();
check("append", els.files.value === "/tmp/b.txt\n/tmp/c.txt");
console.log("fileattach OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("fileattach OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
