import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


def question_part(status="running", executed=False):
    return {
        "type": "tool", "id": "call_1", "name": "question", "executed": executed,
        "state": {"status": status, "input": {"questions": [{
            "header": "H", "question": "Q?", "multiple": False,
            "options": [
                {"label": "A", "description": "desc A"},
                {"label": "B", "description": ""},
            ],
        }]}},
    }


def assistant_msg(parts):
    return {"type": "assistant", "id": "msg_1", "content": parts}


class QuestionEntryTest(unittest.TestCase):
    def test_pending(self):
        entries = baton.question_entries(question_part())
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["role"], "question")
        self.assertEqual(entry["id"], "call_1")
        self.assertEqual(entry["index"], 0)
        self.assertEqual(entry["header"], "H")
        self.assertEqual(entry["text"], "Q?")
        self.assertTrue(entry["pending"])
        self.assertEqual([o["label"] for o in entry["options"]], ["A", "B"])

    def test_multiple_questions(self):
        p = question_part()
        p["state"] = {"status": "running", "input": {"questions": [
            {"header": "H1", "question": "Q1?", "options": [{"label": "A", "description": ""}]},
            {"header": "H2", "question": "Q2?", "multiple": True,
             "options": [{"label": "B", "description": ""}, {"label": "C", "description": ""}]},
        ]}}
        entries = baton.question_entries(p)
        self.assertEqual(len(entries), 2)
        self.assertEqual([e["text"] for e in entries], ["Q1?", "Q2?"])
        self.assertEqual([e["index"] for e in entries], [0, 1])
        self.assertTrue(all(e["pending"] for e in entries))
        self.assertTrue(entries[1]["multiple"])

    def test_answered(self):
        entries = baton.question_entries(question_part(status="answered", executed=True))
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["pending"])

    def test_not_question(self):
        self.assertEqual(baton.question_entries({"type": "text", "text": "hi"}), [])
        self.assertEqual(baton.question_entries({"type": "tool", "name": "shell", "id": "c"}), [])
        self.assertEqual(baton.question_entries(None), [])
        self.assertEqual(baton.question_entries({
            "type": "tool", "name": "question", "id": "c",
            "state": {"status": "running", "input": {"questions": []}},
        }), [])


class AnswerRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_oc = baton.oc_request
        self.calls = []

    def tearDown(self):
        baton.oc_request = self.orig_oc
        self.tmp.cleanup()

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=self.tmp.name)
        return handler

    def fake_oc(self, messages):
        def call(method, path, body=None, timeout=120):
            if path.startswith("/api/session/ses_1/message"):
                return {"data": messages}
            if path.startswith("/api/session/active"):
                return {"data": {}}
            if method == "POST" and path == "/api/session/ses_1/prompt":
                self.calls.append(body)
                return {"data": {"id": "msg_x"}}
            raise AssertionError(f"unexpected: {method} {path}")
        return call

    def test_answer_pending(self):
        baton.oc_request = self.fake_oc([assistant_msg([question_part()])])
        result = self.handler().answer_question_route(
            {"sessionID": "ses_1", "callID": "call_1", "label": "A"})
        self.assertEqual(result["sessionID"], "ses_1")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["text"], "A")
        self.assertEqual(self.calls[0]["delivery"], "steer")

    def test_unknown_call(self):
        baton.oc_request = self.fake_oc([assistant_msg([question_part()])])
        with self.assertRaises(baton.RelayError) as ctx:
            self.handler().answer_question_route(
                {"sessionID": "ses_1", "callID": "call_9", "label": "A"})
        self.assertEqual(ctx.exception.status, 404)

    def test_already_answered(self):
        baton.oc_request = self.fake_oc(
            [assistant_msg([question_part(status="answered", executed=True)])])
        with self.assertRaises(baton.RelayError) as ctx:
            self.handler().answer_question_route(
                {"sessionID": "ses_1", "callID": "call_1", "label": "A"})
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
