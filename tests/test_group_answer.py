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
class GroupAnswerGuardTest(unittest.TestCase):
    def test_double_submit_is_ignored_and_button_restores(self):
        script = extract("combineGroupAnswers") + extract("submitGroupAnswers") + r'''
const state = { current: { id: "ses_1" } };
let statusText = "";
function setStatus(t) { statusText = t; }
function collectSelectedLabels(opts) { return (opts && opts.picked) ? ["A"] : []; }
let answerCalls = 0;
let resolvers = [];
function answerQuestion(callID, text, button) {
  answerCalls += 1;
  return new Promise((resolve) => resolvers.push(resolve));
}
const itemStub = {
  querySelector: (sel) => sel === ".qopts" ? { picked: true } : { value: "" },
};
const cardStub = { querySelectorAll: () => [itemStub] };
const qgroup = [{ id: "q1", pending: true, header: "H1" }];
const button = { disabled: false, textContent: "まとめて回答" };
function check(name, actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    console.error(name + " failed: got " + JSON.stringify(actual) + " want " + JSON.stringify(expected));
    process.exit(1);
  }
}
(async () => {
  const p1 = submitGroupAnswers(cardStub, qgroup, button);
  const p2 = submitGroupAnswers(cardStub, qgroup, button);
  await Promise.resolve();
  await Promise.resolve();
  check("single-flight", answerCalls, 1);
  check("btn-disabled", button.disabled, true);
  check("btn-label", button.textContent, "回答中…");
  resolvers.forEach((r) => r());
  resolvers = [];
  await p1;
  await p2;
  check("btn-enabled", button.disabled, false);
  check("btn-label-restored", button.textContent, "まとめて回答");
  // 未回答が残る場合は送信せずボタンも触らない。
  const button2 = { disabled: false, textContent: "まとめて回答" };
  const added = [];
  let scrolled = 0;
  const itemEmpty = {
    querySelector: (sel) => sel === ".qopts" ? {} : { value: "" },
    classList: { add: (c) => added.push(c), remove: () => {} },
    scrollIntoView: () => { scrolled += 1; },
  };
  const cardStub2 = { querySelectorAll: () => [itemStub, itemEmpty] };
  await submitGroupAnswers(cardStub2,
    [{ id: "q1", pending: true, header: "H1" }, { id: "q2", pending: true, header: "H2" }],
    button2);
  check("missing-no-send", answerCalls, 1);
  check("missing-status", statusText, "未回答の質問があります（H2）");
  check("missing-highlight", added, ["missing"]);
  check("missing-scrolled", scrolled, 1);
  check("missing-btn-untouched", [button2.disabled, button2.textContent], [false, "まとめて回答"]);
  // ヘッダーの無い質問は従来の案内にする。
  const itemEmpty2 = {
    querySelector: (sel) => sel === ".qopts" ? {} : { value: "" },
  };
  await submitGroupAnswers({ querySelectorAll: () => [itemEmpty2] },
    [{ id: "q3", pending: true, header: "" }], button2);
  check("missing-status-nohead", statusText, "すべての質問に回答してください");
  console.log("group-answer OK");
})().catch((e) => { console.error("FAILED: " + (e && e.stack || e)); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("group-answer OK", result.stdout)


class GroupAnswerWiringTest(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("if (button && button.disabled) return;", SOURCE)
        self.assertIn('button.textContent = "回答中…";', SOURCE)
        # 未回答の質問を枠で強調し、その項目までスクロールする（v0.10.531）。
        self.assertIn(".qitem.missing { outline:2px solid var(--danger);", SOURCE)
        self.assertIn("未回答の質問があります（", SOURCE)
        self.assertIn("item.scrollIntoView({block: \"nearest\", behavior: \"smooth\"});", SOURCE)
        self.assertIn('box.addEventListener("click", clearMissing);', SOURCE)
        self.assertIn('box.addEventListener("input", clearMissing);', SOURCE)


if __name__ == "__main__":
    unittest.main()
