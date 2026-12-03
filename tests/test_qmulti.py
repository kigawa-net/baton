import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- question multi (shared, testable) ---"
END = "// --- /question multi ---"


def extract_function(source, name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(source)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class QuestionMultiTest(unittest.TestCase):
    def test_multi_select(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + "\n"
        script += extract_function(SOURCE, "answerQuestion")
        script += extract_function(SOURCE, "appendQuestionUI")
        script += r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function makeEl(tag) {
  const el = {
    tag, children: [], dataset: {}, attrs: {}, className: "",
    textContent: "", title: "", onclick: null, disabled: false,
    getAttribute(k) { return this.attrs[k]; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    appendChild(c) { this.children.push(c); return c; },
    closest(sel) { return null; },
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
    listeners: {},
    querySelectorAll(sel) {
      const m = sel.match(/^button\[aria-pressed="([^"]+)"\]$/);
      if (!m) return [];
      return this.children.filter((c) => c.tag === "button" && c.attrs["aria-pressed"] === m[1]);
    },
  };
  return el;
}
const calls = [];
const statuses = [];
globalThis.document = { createElement: (tag) => makeEl(tag) };
globalThis.state = { current: { id: "ses_1" }, lastMessages: [] };
globalThis.setStatus = (t) => { statuses.push(t); };
globalThis.fail = (e) => { statuses.push("fail:" + (e && e.message)); };
globalThis.markQuestionAnswered = () => {};
globalThis.loadMessages = async () => {};
globalThis.loadSessions = async () => {};
globalThis.api = async (path, opts) => { calls.push(JSON.parse(opts.body)); return {}; };

async function main() {
  // single: immediate answer
  const box1 = makeEl("div");
  appendQuestionUI(box1, { id: "c1", index: 0, pending: true, multiple: false,
    options: [{ label: "A" }, { label: "B" }] });
  check("single-btns", box1.children[0].children.length, 2);
  await box1.children[0].children[0].onclick();
  check("single-label", calls.length, 1);
  check("single-body", calls[0].label, "A");
  calls.length = 0;

  // multi: toggle then submit
  const box2 = makeEl("div");
  appendQuestionUI(box2, { id: "c2", index: 0, pending: true, multiple: true,
    options: [{ label: "A" }, { label: "B" }, { label: "C" }] });
  const opts = box2.children[0];
  check("multi-btns", opts.children.length, 4); // 3 toggles + submit
  const btns = opts.children.slice(0, 3);
  check("pressed-init", btns.map((b) => b.attrs["aria-pressed"]), ["false", "false", "false"]);
  btns[0].onclick();
  btns[2].onclick();
  btns[0].onclick(); // off
  btns[0].onclick(); // on again
  check("pressed", btns.map((b) => b.attrs["aria-pressed"]), ["true", "false", "true"]);
  await opts.children[3].onclick();
  check("multi-calls", calls.length, 1);
  check("multi-label", calls[0].label, "A\nC");
  check("multi-callid", calls[0].callID, "c2");
  calls.length = 0;

  // multi: submit with none selected
  const box3 = makeEl("div");
  appendQuestionUI(box3, { id: "c3", index: 0, pending: true, multiple: true,
    options: [{ label: "A" }] });
  await box3.children[0].children[1].onclick();
  check("empty-no-call", calls.length, 0);
  check("empty-status", statuses[statuses.length - 1], "選択肢を選んでください");

  // pure helpers
  check("collect-empty", collectSelectedLabels(null), []);
  check("toggle-nil", toggleOptionButton(null), false);
  console.log("qmulti OK");
}
main().catch((e) => { console.error("ERR " + (e && e.stack)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("qmulti OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
