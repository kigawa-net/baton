import importlib.machinery
import importlib.util
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_under_test", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_under_test", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)

# 回答は steer でその場に流れる（実測 0〜54 秒）。中断はそれより遥かに離れる。
T0 = 1_797_600_000_000


def make_part(status="error", completed=T0 + 5_000, output=None, executed=False, has_time=True):
    state = {
        "status": status,
        "input": {"questions": [{
            "question": "どれにしますか？",
            "header": "選択",
            "options": [{"label": "A"}, {"label": "B"}],
        }]},
    }
    if output is not None:
        state["output"] = output
    part = {
        "type": "tool",
        "id": "call_x",
        "name": "question",
        "executed": executed,
        "state": state,
        "time": {"created": T0, "ran": T0 + 1_000},
    }
    if has_time and completed is not None:
        part["time"]["completed"] = completed
    return part


class QuestionInterruptedServerTest(unittest.TestCase):
    def entries(self, part, **kwargs):
        out = baton.question_entries(part, **kwargs)
        self.assertEqual(len(out), 1)
        return out[0]

    def test_pending_is_not_interrupted(self):
        entry = self.entries(make_part(status="running", completed=None),
                             next_user="A", next_user_at=T0 + 60_000)
        self.assertTrue(entry["pending"])
        self.assertEqual(entry["answer"], "")
        self.assertFalse(entry["interrupted"])

    def test_answer_arriving_right_after_the_tool_stops_counts(self):
        # 回答はツール停止とほぼ同時に流れる（実測 0〜54 秒）。
        entry = self.entries(make_part(), next_user="B", next_user_at=T0 + 5_000 + 4_000)
        self.assertFalse(entry["pending"])
        self.assertEqual(entry["answer"], "B")
        self.assertFalse(entry["interrupted"])

    def test_a_much_later_message_is_not_the_answer(self):
        # pod の停止で質問が切られたあと、15分後に別件の発言が来た。
        entry = self.entries(make_part(), next_user="進めて",
                             next_user_at=T0 + 5_000 + 900_000)
        self.assertEqual(entry["answer"], "")
        self.assertTrue(entry["interrupted"])

    def test_no_following_message_is_interrupted(self):
        entry = self.entries(make_part())
        self.assertEqual(entry["answer"], "")
        self.assertTrue(entry["interrupted"])

    def test_tool_output_still_wins(self):
        entry = self.entries(make_part(output="回答はAです"), next_user="進めて",
                             next_user_at=T0 + 5_000 + 900_000)
        self.assertEqual(entry["answer"], "回答はAです")
        self.assertFalse(entry["interrupted"])

    def test_gap_boundary(self):
        # 120 秒までは回答、それを超えたら中断。
        ok = self.entries(make_part(), next_user="B",
                          next_user_at=T0 + 5_000 + baton.QUESTION_ANSWER_GAP_MAX * 1000)
        self.assertFalse(ok["interrupted"])
        ng = self.entries(make_part(), next_user="B",
                          next_user_at=T0 + 5_000 + (baton.QUESTION_ANSWER_GAP_MAX + 1) * 1000)
        self.assertTrue(ng["interrupted"])

    def test_answer_a_hair_before_the_stop_still_counts(self):
        # 発言の時刻が停止よりわずかに先に来る場合があるので、少しだけ許す。
        entry = self.entries(make_part(), next_user="B",
                             next_user_at=T0 + 5_000 - 10_000)
        self.assertEqual(entry["answer"], "B")

    def test_missing_stop_time_keeps_old_behaviour(self):
        # 停止時刻を取れない版があるので、そのときは従来どおり発言を信じる。
        entry = self.entries(make_part(completed=None), next_user="B",
                             next_user_at=T0 + 5_000 + 900_000)
        self.assertEqual(entry["answer"], "B")
        self.assertFalse(entry["interrupted"])

    def test_without_user_time_keeps_old_behaviour(self):
        # 時刻を渡さない呼び出し（既存の呼び出し元）は従来どおり。
        entry = self.entries(make_part(), superseded=True, next_user="B")
        self.assertEqual(entry["answer"], "B")
        self.assertFalse(entry["interrupted"])


def extract_function(source, name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(source)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class QuestionInterruptedUITest(unittest.TestCase):
    def run_ui(self, script_tail):
        script = extract_function(SOURCE, "appendQuestionUI") + "\n" + script_tail
        result = subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0,
                         msg=result.stdout + result.stderr)

    def test_interrupted_card_offers_a_reask(self):
        self.run_ui(r'''
function makeEl(tag) {
  return {
    tag, children: [], dataset: {}, attrs: {}, className: "", textContent: "",
    title: "", onclick: null, disabled: false,
    getAttribute(k) { return this.attrs[k]; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    appendChild(c) { this.children.push(c); return c; },
    closest() { return null; },
    addEventListener() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
  };
}
globalThis.document = { createElement: (tag) => makeEl(tag) };
globalThis.state = { current: { id: "ses_1" }, lastMessages: [] };
const usages = [];
const sent = [];
globalThis.localStorage = {};
globalThis.usageRecord = (store, key) => { usages.push(key); };
globalThis.usageRecordServer = (key) => { usages.push(key); };
globalThis.send = (text) => { sent.push(text); };

function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function child(box, cls) {
  return box.children.find((c) => (c.className || "").indexOf(cls) >= 0) || null;
}

// 中断された質問: 未回答と明示し、その場で出し直せる。
const box1 = makeEl("div");
appendQuestionUI(box1, { id: "c1", index: 0, pending: false, interrupted: true,
  options: [{ label: "A" }], answer: "" });
const note1 = child(box1, "qinterrupted");
check("note-text", note1 && note1.textContent, "未回答（質問が中断されました）");
const reask = child(box1, "qreask");
check("reask-exists", !!reask, true);
reask.onclick();
check("reask-usage", usages, ["ui:q-reask", "ui:q-reask"]);
check("reask-sent", sent.length, 1);
check("reask-sent-text", sent[0].indexOf("中断") >= 0, true);

// 回答済み: 従来どおり「回答済み」で再出題ボタンは出さない。
const box2 = makeEl("div");
appendQuestionUI(box2, { id: "c2", index: 0, pending: false, interrupted: false,
  options: [{ label: "A" }], answer: "" });
check("done-text", child(box2, "muted") && child(box2, "muted").textContent, "回答済み");
check("done-no-reask", child(box2, "qreask"), null);

// 回答の控えがあるときは従来どおり。
const box3 = makeEl("div");
appendQuestionUI(box3, { id: "c3", index: 0, pending: false, interrupted: false,
  options: [{ label: "A" }], answer: "B" });
check("answer-text", child(box3, "qanswer") && child(box3, "qanswer").textContent, "回答: B");
check("answer-no-reask", child(box3, "qreask"), null);

// 回答待ちはこれまで通りボタンを出す（中断扱いにならない）。
const box4 = makeEl("div");
appendQuestionUI(box4, { id: "c4", index: 0, pending: true, interrupted: false,
  options: [{ label: "A" }, { label: "B" }] });
check("pending-opts", box4.children[0].children.length, 2);
check("pending-no-reask", child(box4, "qreask"), null);
''')


if __name__ == "__main__":
    unittest.main()
