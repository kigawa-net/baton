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
const apiCalls = [];
const statuses = [];
let confirmed = [];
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
globalThis.confirm = (msg) => { confirmed.push(msg); return true; };
globalThis.api = async (path, opts) => { apiCalls.push([path, JSON.parse(opts.body)]); return {ok: true, command: JSON.parse(opts.body).command, directory: "/tmp/work", stdout: "hi\n", stderr: "", exit: 0, truncated: false}; };
globalThis.showExecResult = (data) => { globalThis.shown = data; };
globalThis.setStatus = (t) => { statuses.push(t); };
globalThis.fail = (e) => { statuses.push("fail:" + e); };
globalThis.usageRecord = () => {};
globalThis.usageRecordServer = () => {};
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
check("shell-labels", btnLabels(preShell), ["実行", "対話", "コピー"]);
check("python-labels", btnLabels(prePy), ["コピー"]);
check("plain-labels", btnLabels(prePlain), ["実行", "対話", "コピー"]);
check("nocode-skipped", preNoCode.children.length, 0);
// copy still works
preShell.children[2].onclick();
check("copies-code", copied, ["echo hi"]);
// run posts to /exec with session directory, result inline after the pre
await preShell.children[0].onclick();
check("exec-path", apiCalls[0][0], "/exec");
check("exec-command", apiCalls[0][1].command, "echo hi");
check("exec-dir", apiCalls[0][1].directory, "/tmp/work");
let inline1 = preShell.nextSibling;
check("inline-class", inline1 && inline1.className, "exec-inline");
check("inline-badge", inline1.children[0].children[1].textContent, "exit 0");
check("inline-out", inline1.children[1].textContent, "hi\n");
// 実行結果をコピーできる（ヘッダーの「コピー」）
inline1.children[0].children[2].onclick();
check("copies-output", copied[copied.length - 1], "hi\n");
check("copy-label", inline1.children[0].children[2].textContent, "コピー");
// 実行中（exit なし）はコピーボタンを出さない
const preExtra = makePre("echo z", "bash");
box.children.push(preExtra);
preExtra.parentNode = box;
const running = execInlineResult(preExtra, "$ echo z", "実行中…", null);
check("running-no-copy", running.children[0].children.length, 2);
check("dialog-unused", globalThis.shown, undefined);
// re-run replaces the previous inline result (no duplicates)
await preShell.children[0].onclick();
let inlineCount = 0;
for (let sib = preShell.nextSibling; sib && sib.className.split(" ").includes("exec-inline"); sib = sib.nextSibling) inlineCount++;
check("inline-single", inlineCount, 1);
// $ prompts are stripped
const prePrompt = makePre("$ echo a\n$ echo b", "console");
box.children.push(prePrompt);
prePrompt.parentNode = box;
decorateCodeBlocks(box);
await prePrompt.children[0].onclick();
check("prompt-stripped", apiCalls[2][1].command, "echo a\necho b");
// confirm は出さない（そのまま実行する）
check("no-confirm", confirmed.length, 0);
// idempotent
decorateCodeBlocks(box);
check("no-dup", preShell.children.filter((c) => c.textContent === "実行").length, 1);
check("no-dup-term", preShell.children.filter((c) => c.textContent === "対話").length, 1);
check("no-dup-copy", preShell.children.filter((c) => c.textContent === "コピー").length, 1);
// result blocks are not decorated
inline1 = preShell.nextSibling;
check("result-no-btn", inline1.children[1].children.length, 0);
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
        # タッチ端末は常時表示のまま。
        self.assertIn(".md pre .copybtn, .md .mermaidbox .copybtn, .sessionrow .sessionmove, .sessionrow .sessionadvance, .sessionrow .sessionmerge { opacity:1; }", SOURCE)
