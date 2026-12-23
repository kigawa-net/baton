import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class PreviewToggleWiringTest(unittest.TestCase):
    def test_button_disabled_for_non_previewable(self):
        self.assertIn('<button id="file-preview-toggle" class="secondary" disabled title="プレビューできるのは HTML・Markdown・メディアのファイルです">プレビュー</button>', SOURCE)
        self.assertIn("function canTogglePreview(rel, preview)", SOURCE)
        self.assertIn("function syncFilePreviewButton()", SOURCE)
        self.assertIn("syncFilePreviewButton();", SOURCE)
        idx = SOURCE.index("function syncFilePreviewButton()")
        block = SOURCE[idx:idx + 400]
        self.assertIn("btn.disabled = !can;", block)

    def test_status_cleared_on_session_switch(self):
        idx = SOURCE.index("async function selectSession(id, opts)")
        block = SOURCE[idx:idx + 1100]
        self.assertIn('if (changed) {', block)
        self.assertIn('setStatus("");', block)


@unittest.skipUnless(shutil.which("node"), "node is required")
class PreviewToggleRuntimeTest(unittest.TestCase):
    def test_can_toggle_preview(self):
        def extract(name):
            import re
            m = re.search(r"function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n", SOURCE)
            assert m, name
            return m.group(0)
        script = (extract("isHtmlFile") + extract("isMarkdownFile") + extract("canTogglePreview") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("none", canTogglePreview("", null), false);
check("html", canTogglePreview("a.html", null), true);
check("md", canTogglePreview("docs/a.md", null), true);
check("text", canTogglePreview("a.txt", null), false);
check("text-previewing", canTogglePreview("a.txt", "media"), true);
check("html-preview", canTogglePreview("a.html", "html"), true);
check("md-preview", canTogglePreview("a.md", "md"), true);
console.log("previewtoggle OK");
''')
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("previewtoggle OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
