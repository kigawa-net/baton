import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract_function(source, name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    )
    match = pattern.search(source)
    assert match, name
    return match.group(0)


class QuestionHistorySourceTest(unittest.TestCase):
    def test_answered_card_keeps_options(self):
        # 回答済みの質問にも選択肢（押せないチップ）と回答を出す。
        self.assertIn('opts.className = "qopts answered"', SOURCE)
        self.assertIn('chip.className = "qopt"', SOURCE)
        self.assertIn('done.textContent = "回答: " + qmsg.answer', SOURCE)
        # 回答の控えが無ければ従来どおり「回答済み」。
        self.assertIn('done.textContent = "回答済み"', SOURCE)

    def test_answered_styles(self):
        self.assertIn(".qopts.answered", SOURCE)
        self.assertIn(".qopts .qopt", SOURCE)
        self.assertIn(".qanswer", SOURCE)

    def test_sigs_include_answer(self):
        # 回答が届いたら再描画されるよう、署名に回答を含める。
        self.assertIn('(m.options || []).length, m.answer || ""', SOURCE)
        self.assertIn('q.answer || "",', SOURCE)

    def test_server_keeps_answer(self):
        self.assertIn("def question_answer(", SOURCE)
        self.assertIn('next_user=next_user_text[index]', SOURCE)
        self.assertIn('QUESTION_ANSWER_LIMIT = 160', SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class QuestionHistoryRenderTest(unittest.TestCase):
    def render(self, message):
        script = extract_function(SOURCE, "appendQuestionUI") + r'''
function el(tag) {
  return { tag, children: [], className: "", textContent: "", title: "",
    dataset: {}, attrs: {}, onclick: null, disabled: false,
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k]; },
    addEventListener() {},
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const box = el("div");
appendQuestionUI(box, MESSAGE);
console.log(JSON.stringify(box.children.map((c) => ({
  className: c.className, textContent: c.textContent,
  chips: c.children.map((k) => k.textContent),
}))));
'''
        script = script.replace("MESSAGE", message)
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        import json
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_answered_with_answer(self):
        children = self.render(
            '{"pending": false, "answer": "A", "options": [{"label": "A", "description": "dA"}, {"label": "B", "description": ""}]}')
        opts = next((c for c in children if c["className"] == "qopts answered"), None)
        self.assertIsNotNone(opts, children)
        self.assertEqual(opts["chips"], ["A", "B"])
        done = children[-1]
        self.assertEqual(done["className"], "qanswer")
        self.assertEqual(done["textContent"], "回答: A")

    def test_answered_without_answer(self):
        children = self.render('{"pending": false, "options": [{"label": "A"}]}')
        done = children[-1]
        self.assertEqual(done["className"], "muted")
        self.assertEqual(done["textContent"], "回答済み")

    def test_pending_unchanged(self):
        # 未回答のときは従来どおりボタンを出す（控えのチップにはしない）。
        children = self.render('{"pending": true, "options": [{"label": "A"}]}')
        opts = next((c for c in children if c["className"] == "qopts"), None)
        self.assertIsNotNone(opts, children)
        self.assertNotIn("qopts answered", [c["className"] for c in children])
        self.assertEqual(opts["chips"], ["A"])


if __name__ == "__main__":
    unittest.main()
