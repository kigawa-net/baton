import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class DropzoneWiringTest(unittest.TestCase):
    def test_chat_area_accepts_files(self):
        self.assertIn('<div id="dropzone" style="display:none"><span>📎 ここにドロップして添付</span></div>', SOURCE)
        self.assertIn("#dropzone { position:absolute; inset:0;", SOURCE)
        self.assertIn("main { display:flex; flex-direction:column; min-width:0; min-height:0; position:relative; }", SOURCE)
        self.assertIn("function dropHasFiles(data)", SOURCE)
        self.assertIn('bindDropping($("mainbox"));', SOURCE)
        # 案内が残らないように、ウィンドウ外へのドラッグ終了でも消す。
        self.assertIn('window.addEventListener("dragend", () => { dropDepth = 0; showDropzone(false); });', SOURCE)
        self.assertIn("dropEffect = \"copy\"", SOURCE)
        self.assertIn("チャット側へのドラッグ＆ドロップでも添付できます", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class DropzoneRuntimeTest(unittest.TestCase):
    def test_drop_has_files(self):
        start = "function dropHasFiles(data)"
        end = "function showDropzone(on)"
        script = SOURCE[SOURCE.index(start):SOURCE.index(end)] + r'''
function check(name, cond) {
  if (!cond) { console.error(name + " failed"); process.exit(1); }
}
check("null", dropHasFiles(null) === false);
check("types-files", dropHasFiles({types: ["Files"]}) === true);
check("types-text", dropHasFiles({types: ["text/plain"]}) === false);
check("files", dropHasFiles({types: [], files: [{}]}) === true);
check("empty-files", dropHasFiles({types: [], files: []}) === false);
check("domlist", dropHasFiles({types: {0: "Files", length: 1}}) === true);
console.log("dropzone OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("dropzone OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
