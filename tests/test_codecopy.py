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
async function main() {
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
// minimal DOM stub
const copied = [];
function makeEl(tag) {
  const el = {
    tag, children: [], textContent: "", className: "", title: "", type: "", onclick: null,
    disabled: false, parentNode: null,
    querySelector(sel) {
      if (sel === "code") return this.children.find((c) => c.tag === "code") || null;
      return null;
    },
    querySelectorAll(sel) {
      if (sel !== "pre") return [];
      const found = [];
      const walk = (node) => { for (const c of node.children || []) { if (c.tag === "pre") found.push(c); walk(c); } };
      walk(this);
      return found;
    },
    appendChild(node) { node.parentNode = el; el.children.push(node); return node; },
    insertBefore(node, ref) {
      node.parentNode = el;
      const i = ref ? el.children.indexOf(ref) : -1;
      if (i >= 0) el.children.splice(i, 0, node); else el.children.unshift(node);
      return node;
    },
    removeChild(node) {
      const i = el.children.indexOf(node);
      if (i >= 0) el.children.splice(i, 1);
      node.parentNode = null;
      return node;
    },
    closest(sel) {
      let cur = el;
      while (cur) {
        if (sel === "pre" && cur.tag === "pre") return cur;
        if (sel[0] === "." && String(cur.className || "").split(" ").includes(sel.slice(1))) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
  };
  Object.defineProperty(el, "firstChild", { get() { return el.children[0] || null; } });
  Object.defineProperty(el, "nextSibling", { get() {
    if (!el.parentNode) return null;
    const kids = el.parentNode.children;
    return kids[kids.indexOf(el) + 1] || null;
  } });
  return el;
}
function makePre(codeText, lang) {
  const pre = makeEl("pre");
  const code = makeEl("code");
  code.textContent = codeText;
  if (lang) code.className = "language-" + lang;
  pre.children.push(code);
  pre.querySelector = function (sel) {
    if (sel === ":scope > .copybtn")
      return this.children.find((c) => c.className.split(" ").includes("copybtn")) || null;
    if (sel === "code") return this.children.find((c) => c.tag === "code") || null;
    return null;
  };
  return pre;
}
globalThis.document = { createElement: (tag) => makeEl(tag) };
globalThis.copyMessage = (text, btn) => { copied.push(text); };
globalThis.api = async () => { throw new Error("unexpected api call"); };
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.state = { current: { id: "ses_1", directory: "/tmp/work" } };
const box = makeEl("div");
const preShell = makePre("echo hi", "bash");
const prePy = makePre("print(1)", "python");
const prePlain = makePre("ls -la", "");
const preNoCode = makeEl("pre"); // no code child -> skipped
box.children.push(preShell, prePy, prePlain, preNoCode);
for (const c of box.children) c.parentNode = box;
decorateCodeBlocks(box);
const btnLabels = (pre) => pre.children
  .filter((c) => c.className.split(" ").includes("copybtn"))
  .map((c) => c.textContent);
check("shell-labels", btnLabels(preShell), ["コピー"]);
check("python-labels", btnLabels(prePy), ["コピー"]);
check("plain-labels", btnLabels(prePlain), ["コピー"]);
check("nocode-skipped", preNoCode.children.length, 0);
// 実行ボタンは10日間の利用統計で12/14以降9日間0回だったため削除（v0.10.522）。
// /run コマンドと POST /exec は残す。
check("no-run-btn", btnLabels(preShell), ["コピー"]);
// copy still works
preShell.children[0].onclick();
check("copies-code", copied, ["echo hi"]);
// idempotent
decorateCodeBlocks(box);
check("no-dup-copy", preShell.children.filter((c) => c.textContent === "コピー").length, 1);
decorateCodeBlocks(null);
decorateCodeBlocks({});
check("null-safe", true, true);
console.log("codecopy OK");
}
main().then(() => {}, (e) => { console.error("async failed: " + (e && e.stack || e)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("codecopy OK", result.stdout)


if __name__ == "__main__":
    unittest.main()


class CodeCopyStyleTest(unittest.TestCase):
    def test_button_visible_without_hover(self):
        # コードのコピーボタンは hover しなくても見える（発言コピーは最多クラスの操作）。
        self.assertIn("cursor:pointer; opacity:.3; transition:opacity .15s; }", SOURCE)
        # hover で濃くなる（mermaid の図にも同じボタンを出す）。
        self.assertIn(".md pre:hover .copybtn, .md pre:focus-within .copybtn,", SOURCE)
        self.assertIn(".md .mermaidbox:hover .copybtn, .md .mermaidbox:focus-within .copybtn { opacity:1; }", SOURCE)
        # タッチ端末は常時表示のまま（.sessionrow .sessionmove は移動削除で除いた、v0.10.430）。
        self.assertIn(".md pre .copybtn, .md .mermaidbox .copybtn { opacity:1; }", SOURCE)
