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
function setStatus() {}
function resetPendingId() { state.pendingId = "new-id"; }
const state = { pendingId: "old-id" };
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
els.files.value = "/a.png\n/tmp/b c.png";
els.urls.value = "https://example.com/x";
const tags = () => els.attachtags.children.filter((c) => c.className === "attachtag");
renderAttachTags();
check("tags", tags().length, 4);
// 添付が変わったら送り直しの ID を引き継がない（古い画像が送られるのを防ぐ）。
check("pending-reset", state.pendingId, "new-id");
check("clear-button", els.attachtags.children.filter((c) => c.className.indexOf("attachtag-clear") >= 0).length, 1);
const first = tags()[0];
check("cancel-button", first.children[1].textContent, "×");
first.children[1].onclick();
check("files-left", els.files.value, "/tmp/b c.png");
check("urls-kept", els.urls.value, "https://example.com/x");
check("clip-kept", els.clip.checked, true);
check("tags-after-file", tags().length, 3);
// 3件目はクリップボード。× でチェックを外す。
tags()[2].children[1].onclick();
check("clip-off", els.clip.checked, false);
check("tags-after-clip", tags().length, 2);
// URL の × で URL 欄から消える。
tags()[1].children[1].onclick();
check("urls-left", els.urls.value, "");
check("files-untouched", els.files.value, "/tmp/b c.png");
// 2件以上のときは「すべて外す」でまとめて取り消せる。
els.files.value = "/x.png";
els.urls.value = "https://e.com/y";
els.clip.checked = true;
renderAttachTags();
const clearBtn = els.attachtags.children.filter((c) => c.className.indexOf("attachtag-clear") >= 0)[0];
check("clear-label", clearBtn.textContent, "すべて外す");
clearBtn.onclick();
check("cleared-files", els.files.value, "");
check("cleared-urls", els.urls.value, "");
check("cleared-clip", els.clip.checked, false);
check("cleared-tags", tags().length, 0);
check("cleared-button-gone", els.attachtags.children.length, 0);
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
