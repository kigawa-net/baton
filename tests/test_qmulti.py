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
        script += extract_function(SOURCE, "submitGroupAnswers")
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
      if (sel === ":scope > .qitem") return this.children.filter((c) => c.className === "qitem");
      if (sel === "button") return this.children.filter((c) => c.tag === "button");
      const m = sel.match(/^button\[aria-pressed="([^"]+)"\]$/);
      if (!m) return [];
      return this.children.filter((c) => c.tag === "button" && c.attrs["aria-pressed"] === m[1]);
    },
    querySelector(sel) {
      if (sel === ".qopts") return this.children.find((c) => c.className === "qopts") || null;
      if (sel === ".qfree input") {
        const free = this.children.find((c) => c.className === "qfree");
        return free ? (free.children.find((c) => c.tag === "input") || null) : null;
      }
      return null;
    },
  };
  return el;
}
const calls = [];
const statuses = [];
globalThis.document = { createElement: (tag) => makeEl(tag) };
globalThis.state = { current: { id: "ses_1" }, lastMessages: [] };
globalThis.setStatus = (t) => { statuses.push(t); };
globalThis.startBusyStatus = () => {};
globalThis.stopBusyStatus = () => {};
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
  check("combine", combineGroupAnswers([
    {header: "H1", labels: ["A"], free: ""},
    {header: "H2", labels: ["B", "C"], free: ""},
  ]), {text: "【H1】\nA\n\n【H2】\nB\nC"});
  check("combine-free", combineGroupAnswers([{header: "", labels: ["A"], free: "手入力"}]),
    {text: "【質問1】\n手入力"});
  check("combine-missing", combineGroupAnswers([{header: "H1", labels: [], free: " "}]), {missing: 0});
  check("combine-empty", combineGroupAnswers([]), {text: ""});

  // group card: defer UI (toggles only, free input without send)
  const gbox = makeEl("div");
  appendQuestionUI(gbox, { id: "g", index: 0, pending: true, multiple: false,
    options: [{ label: "A" }, { label: "B" }] }, true);
  check("defer-opts", gbox.children[0].children.length, 2);
  check("defer-pressed", gbox.children[0].children[0].attrs["aria-pressed"], "false");
  check("defer-free", gbox.children[1].children.length, 1);
  check("defer-free-tag", gbox.children[1].children[0].tag, "input");
  // 単一選択のグループ内質問: 別の選択肢を押すと前の選択が外れる
  gbox.children[0].children[0].onclick();
  gbox.children[0].children[1].onclick();
  check("defer-single-pressed",
    gbox.children[0].children.map((b) => b.attrs["aria-pressed"]), ["false", "true"]);
  gbox.children[0].children[1].onclick();
  check("defer-single-off",
    gbox.children[0].children.map((b) => b.attrs["aria-pressed"]), ["false", "false"]);
  // 複数選択のグループ内質問: トグルで複数選べる
  const mgbox = makeEl("div");
  appendQuestionUI(mgbox, { id: "g2", index: 0, pending: true, multiple: true,
    options: [{ label: "A" }, { label: "B" }] }, true);
  mgbox.children[0].children[0].onclick();
  mgbox.children[0].children[1].onclick();
  check("defer-multi-pressed",
    mgbox.children[0].children.map((b) => b.attrs["aria-pressed"]), ["true", "true"]);

  // group submit: answers collected from all items into one call
  const qgroup = [
    { id: "g", index: 0, header: "H1", pending: true, multiple: false,
      options: [{ label: "A" }, { label: "B" }] },
    { id: "g", index: 1, header: "H2", pending: true, multiple: false,
      options: [{ label: "C" }] },
  ];
  const card = makeEl("div");
  for (const q of qgroup) {
    const item = makeEl("div");
    item.className = "qitem";
    appendQuestionUI(item, q, true);
    card.appendChild(item);
  }
  card.children[0].children[0].children[0].onclick(); // H1: A
  card.children[1].children[0].children[0].onclick(); // H2: C
  card.children[1].children[1].children[0].value = ""; // free empty
  await submitGroupAnswers(card, qgroup, makeEl("button"));
  check("group-calls", calls.length, 1);
  check("group-callid", calls[0].callID, "g");
  check("group-label", calls[0].label, "【H1】\nA\n\n【H2】\nC");
  calls.length = 0;

  // group submit: free text wins over toggles
  card.children[0].children[1].children[0].value = "直接入力";
  await submitGroupAnswers(card, qgroup, makeEl("button"));
  check("group-free-calls", calls.length, 1);
  check("group-free-label", calls[0].label, "【H1】\n直接入力\n\n【H2】\nC");
  calls.length = 0;
  card.children[0].children[1].children[0].value = "";

  // group submit: missing answer blocks the call
  card.children[1].children[0].children[0].onclick(); // H2: C off
  await submitGroupAnswers(card, qgroup, makeEl("button"));
  check("group-missing-no-call", calls.length, 0);
  check("group-missing-status", statuses[statuses.length - 1], "未回答の質問があります（H2）");

  // 回答待ちの間は押したボタンを「回答中…」にして、失敗時は元に戻す
  let resolveAnswer;
  let rejectAnswer;
  globalThis.api = (path, opts) => new Promise((resolve, reject) => {
    calls.push(JSON.parse(opts.body));
    resolveAnswer = resolve;
    rejectAnswer = reject;
  });
  const busyBtn = makeEl("button");
  busyBtn.textContent = "A";
  const pendingAnswer = answerQuestion("c9", "A", busyBtn, 0);
  check("answer-busy-text", busyBtn.textContent, "回答中…");
  check("answer-busy-disabled", busyBtn.disabled, true);
  resolveAnswer({});
  await pendingAnswer;
  const failBtn = makeEl("button");
  failBtn.textContent = "B";
  const failedAnswer = answerQuestion("c10", "B", failBtn, 0);
  check("answer-fail-busy-text", failBtn.textContent, "回答中…");
  rejectAnswer(new Error("boom"));
  await failedAnswer;
  check("answer-fail-restored-text", failBtn.textContent, "B");
  check("answer-fail-enabled", failBtn.disabled, false);
  console.log("qmulti OK");
}
main().catch((e) => { console.error("ERR " + (e && e.stack)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("qmulti OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
