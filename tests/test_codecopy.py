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
  return {
    tag, children: [], textContent: "", className: "", title: "", type: "", onclick: null,
    disabled: false,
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
globalThis.api = async (path, opts) => { apiCalls.push([path, JSON.parse(opts.body)]); return {ok: true}; };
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
decorateCodeBlocks(box);
const btnLabels = (pre) => pre.children
  .filter((c) => c.className.split(" ").includes("copybtn"))
  .map((c) => c.textContent);
check("shell-labels", btnLabels(preShell), ["実行", "コピー"]);
check("python-labels", btnLabels(prePy), ["コピー"]);
check("plain-labels", btnLabels(prePlain), ["実行", "コピー"]);
check("nocode-skipped", preNoCode.children.length, 0);
// copy still works
preShell.children[1].onclick();
check("copies-code", copied, ["echo hi"]);
// run posts to /exec with session directory
await preShell.children[0].onclick();
check("exec-path", apiCalls[0][0], "/exec");
check("exec-command", apiCalls[0][1].command, "echo hi");
check("exec-dir", apiCalls[0][1].directory, "/tmp/work");
check("exec-shown", globalThis.shown.ok, true);
// $ prompts are stripped
const prePrompt = makePre("$ echo a\n$ echo b", "console");
box.children.push(prePrompt);
decorateCodeBlocks(box);
await prePrompt.children[0].onclick();
check("prompt-stripped", apiCalls[1][1].command, "echo a\necho b");
// confirm dialog shows command and directory
check("confirm-has-dir", confirmed[0].includes("/tmp/work"), true);
check("confirm-has-cmd", confirmed[0].includes("echo hi"), true);
// idempotent
decorateCodeBlocks(box);
check("no-dup", preShell.children.filter((c) => c.textContent === "実行").length, 1);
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
