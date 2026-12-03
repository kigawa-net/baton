import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- code copy (shared, testable) ---"
END = "// --- /code copy ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class CodeCopyTest(unittest.TestCase):
    def test_decorate(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
// minimal DOM stub
const copied = [];
function makeEl(tag) {
  return {
    tag, children: [], textContent: "", className: "", title: "", type: "", onclick: null,
    querySelector(sel) {
      if (sel === "code") return this.children.find((c) => c.tag === "code") || null;
      return null;
    },
    querySelectorAll(sel) {
      if (sel === "pre") return this.children.filter((c) => c.tag === "pre");
      return [];
    },
    insertBefore(node, ref) { this.children.unshift(node); },
  };
}
function makePre(codeText) {
  const pre = makeEl("pre");
  const code = makeEl("code");
  code.textContent = codeText;
  pre.children.push(code);
  pre.querySelector = function (sel) {
    if (sel === ":scope > .copybtn") return this.children.find((c) => c.className === "copybtn") || null;
    if (sel === "code") return this.children.find((c) => c.tag === "code") || null;
    return null;
  };
  return pre;
}
globalThis.document = { createElement: (tag) => makeEl(tag) };
globalThis.copyMessage = (text, btn) => { copied.push(text); };
const box = makeEl("div");
const pre1 = makePre("echo hi");
const pre2 = makeEl("pre"); // no code child -> skipped
box.children.push(pre1, pre2);
decorateCodeBlocks(box);
check("btn-added", pre1.children.filter((c) => c.className === "copybtn").length, 1);
check("btn-label", pre1.children[0].textContent, "コピー");
check("nocode-skipped", pre2.children.length, 0);
pre1.children[0].onclick();
check("copies-code", copied, ["echo hi"]);
decorateCodeBlocks(box); // idempotent
check("no-dup", pre1.children.filter((c) => c.className === "copybtn").length, 1);
decorateCodeBlocks(null);
decorateCodeBlocks({});
check("null-safe", true, true);
console.log("codecopy OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("codecopy OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
