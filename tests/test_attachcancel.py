"""添付タグの × で、その添付だけを取り消せる。"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class AttachCancelTest(unittest.TestCase):
    def test_x_removes_only_that_attachment(self):
        script = extract("removeAttachItem") + extract("renderAttachTags") + r'''
function makeEl() {
  return {
    children: [],
    _text: "",
    className: "",
    title: "",
    type: "",
    onclick: null,
    checked: false,
    value: "",
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v); if (v === "") this.children = []; },
    appendChild(c) { this.children.push(c); return c; },
    setAttribute() {},
  };
}
const document = { createElement: () => makeEl() };
const els = { files: makeEl(), urls: makeEl(), clip: { checked: true }, attachtags: makeEl() };
function $(id) { return els[id]; }
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
els.files.value = "/a.png\n/tmp/b c.png";
els.urls.value = "https://example.com/x";
renderAttachTags();
check("tags", els.attachtags.children.length, 4);
const first = els.attachtags.children[0];
check("cancel-button", first.children[1].textContent, "×");
first.children[1].onclick();
check("files-left", els.files.value, "/tmp/b c.png");
check("urls-kept", els.urls.value, "https://example.com/x");
check("clip-kept", els.clip.checked, true);
check("tags-after-file", els.attachtags.children.length, 3);
// 3件目はクリップボード。× でチェックを外す。
els.attachtags.children[2].children[1].onclick();
check("clip-off", els.clip.checked, false);
check("tags-after-clip", els.attachtags.children.length, 2);
// URL の × で URL 欄から消える。
els.attachtags.children[1].children[1].onclick();
check("urls-left", els.urls.value, "");
check("files-untouched", els.files.value, "/tmp/b c.png");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
