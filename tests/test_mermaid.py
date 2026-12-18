import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def block(start, end):
    return SOURCE[SOURCE.index(start) + len(start):SOURCE.index(end)]


CODE_COPY = block("// --- code copy (shared, testable) ---", "// --- /code copy ---")
MERMAID = block("// --- mermaid render (shared, testable) ---", "// --- /mermaid render ---")

STUBS = r'''
// --- DOM stub（test_codecopy.py と同じ形） ---
const copied = [];
let loadMode = "ok";
const scriptLoads = [];
const mermaidCalls = { init: [], runs: [], mode: "ok" };
function makeEl(tag) {
  const el = {
    tag, children: [], title: "", type: "", onclick: null,
    parentNode: null, textContent: "",
  };
  let cn = "";
  Object.defineProperty(el, "className", {
    get() { return cn; },
    set(v) { cn = String(v); },
  });
  const classes = () => cn.split(" ").filter(Boolean);
  el.classList = {
    add: (...names) => { cn = [...new Set([...classes(), ...names])].join(" "); },
    remove: (...names) => { cn = classes().filter((n) => !names.includes(n)).join(" "); },
    toggle: (n) => { cn = classes().includes(n) ? classes().filter((x) => x !== n).join(" ")
      : [...classes(), n].join(" "); return classes().includes(n); },
    contains: (n) => classes().includes(n),
  };
  Object.defineProperty(el, "isConnected", { get() {
    let node = el;
    while (node.parentNode) node = node.parentNode;
    return !!(node && node._root);
  } });
  Object.defineProperty(el, "firstChild", { get() { return el.children[0] || null; } });
  Object.defineProperty(el, "nextSibling", { get() {
    if (!el.parentNode) return null;
    const kids = el.parentNode.children;
    return kids[kids.indexOf(el) + 1] || null;
  } });
  el.appendChild = (node) => el.insertBefore(node, null);
  el.insertBefore = (node, ref) => {
    node.parentNode = el;
    const i = ref ? el.children.indexOf(ref) : -1;
    if (i >= 0) el.children.splice(i, 0, node); else el.children.push(node);
    return node;
  };
  el.removeChild = (node) => {
    const i = el.children.indexOf(node);
    if (i >= 0) el.children.splice(i, 1);
    node.parentNode = null;
    return node;
  };
  el.querySelector = () => null;
  el.querySelectorAll = (sel) => {
    if (sel !== "pre") return [];
    const found = [];
    const walk = (node) => { for (const c of node.children || []) { if (c.tag === "pre") found.push(c); walk(c); } };
    walk(el);
    return found;
  };
  el.closest = () => null;
  return el;
}
function makePre(codeText, lang) {
  const pre = makeEl("pre");
  const code = makeEl("code");
  code.textContent = codeText;
  if (lang) code.className = "language-" + lang;
  pre.children.push(code);
  pre.querySelector = (sel) => {
    if (sel === ":scope > .copybtn")
      return pre.children.find((c) => String(c.className).split(" ").includes("copybtn")) || null;
    if (sel === "code") return pre.children.find((c) => c.tag === "code") || null;
    return null;
  };
  return pre;
}
globalThis.document = { createElement: (tag) => makeEl(tag) };
globalThis.copyMessage = (text) => { copied.push(text); };
globalThis.loadScriptOnce = async (src) => {
  scriptLoads.push(src);
  if (loadMode === "fail") throw new Error("読込失敗: " + src);
};
globalThis.window = globalThis;
window.mermaid = {
  initialize: (opts) => mermaidCalls.init.push(opts),
  run: async ({ nodes }) => {
    mermaidCalls.runs.push(nodes.map((n) => n.textContent));
    if (mermaidCalls.mode === "fail") throw new Error("parse error");
    for (const n of nodes) n.children.push(makeEl("svg"));
    return { svg: "<svg></svg>" };
  },
};
async function flush(ms = 200) { await new Promise((r) => setTimeout(r, ms)); }
'''


@unittest.skipUnless(shutil.which("node"), "node is required")
class MermaidTest(unittest.TestCase):
    def test_vendored_library(self):
        """mermaid 本体が同梱され、/vendor/mermaid.js で配信される。"""
        self.assertIn('MERMAID_JS = r"""', SOURCE)
        self.assertIn('globalThis["mermaid"]', SOURCE)
        self.assertIn('if path == "/vendor/mermaid.js":', SOURCE)
        self.assertIn('send_vendor(MERMAID_JS, "application/javascript; charset=utf-8")',
                      SOURCE)
        self.assertIn('loadScriptOnce("/vendor/mermaid.js")', SOURCE)
        self.assertIn('codeBlockLanguage(code) === "mermaid"', SOURCE)

    def test_render_flow(self):
        script = STUBS + CODE_COPY + MERMAID + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
async function main() {
  // 1) mermaid ブロックは図になり、ソースは隠れる
  const box1 = makeEl("div"); box1._root = true;
  const pre1 = makePre("graph TD\nA-->B", "mermaid");
  const prePy = makePre("print(1)", "python");
  box1.children.push(pre1, prePy);
  for (const c of box1.children) c.parentNode = box1;
  decorateCodeBlocks(box1);
  check("queued", mermaidPending.has(pre1), true);
  await flush();
  check("box-inserted", box1.children.length, 3);
  check("box-class", box1.children[1].className, "mermaidbox");
  const target = box1.children[1].children.find((c) => c.className === "mermaid");
  check("target-src", target.textContent, "graph TD\nA-->B");
  check("pre-hidden", pre1.classList.contains("mermaid-src"), true);
  check("run-called", mermaidCalls.runs, [["graph TD\nA-->B"]]);
  check("init-strict", mermaidCalls.init[0].securityLevel, "strict");
  check("lazy-load", scriptLoads, ["/vendor/mermaid.js"]);
  check("plain-untouched", box1.children.filter((c) => c.className === "mermaidbox").length, 1);
  const boxBtn = box1.children[1].children.find((c) => String(c.className).split(" ").includes("copybtn"));
  boxBtn.onclick();
  check("box-copies-src", copied[copied.length - 1], "graph TD\nA-->B");

  // 2) 長いソースでも図になり、「全体を表示」は出ない。ライブラリの再読込もしない
  const box2 = makeEl("div"); box2._root = true;
  const long = Array.from({length: 40}, (_, i) => "n" + i + "[x" + i + "]").join("\n");
  const preL = makePre(long, "mermaid");
  box2.children.push(preL);
  preL.parentNode = box2;
  decorateCodeBlocks(box2);
  await flush();
  check("order", box2.children.map((c) => c.className), ["collapsed mermaid-src", "mermaidbox", "codemore"]);
  check("long-hidden", preL.classList.contains("mermaid-src"), true);
  check("no-reload", scriptLoads.length, 1);

  // 3) 描画できない定義は元のコードブロックに戻る
  mermaidCalls.mode = "fail";
  const box3 = makeEl("div"); box3._root = true;
  const pre3 = makePre("graph TD\nA-->B", "mermaid");
  box3.children.push(pre3);
  pre3.parentNode = box3;
  decorateCodeBlocks(box3);
  await flush();
  check("fail-box-removed", box3.children.length, 1);
  check("fail-pre-back", pre3.classList.contains("mermaid-src"), false);
  mermaidCalls.mode = "ok";

  // 4) ライブラリが読めないときはソースのまま。以後も読み込みを試みない
  mermaidLibs = "unloaded"; mermaidInited = false; mermaidPending.clear();
  loadMode = "fail";
  const box4 = makeEl("div"); box4._root = true;
  const pre4 = makePre("graph TD\nA-->B", "mermaid");
  box4.children.push(pre4);
  pre4.parentNode = box4;
  decorateCodeBlocks(box4);
  await flush();
  check("offline-no-box", box4.children.length, 1);
  check("offline-visible", pre4.classList.contains("mermaid-src"), false);
  decorateCodeBlocks(box4);
  await flush();
  check("offline-no-more-loads", scriptLoads.length, 2);
  check("offline-failed-state", mermaidLibs, "failed");
  console.log("mermaid OK");
}
main().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("mermaid OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
