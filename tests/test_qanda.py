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
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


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

    def test_string_questions_ignored(self):
        # 中断された呼び出しでは questions が文字列のまま残ることがある。
        # 以前は文字列を1文字ずつ列挙して空の質問を量産していた。
        # JSON として読めないものは無視する。
        p = question_part(status="aborted", executed=False)
        p["state"] = {"status": "aborted",
                      "input": {"questions": "[{broken"}}
        self.assertEqual(baton.question_entries(p), [])

    def test_string_questions_parsed(self):
        # JSON 文字列なら復元して表示する。
        p = question_part(status="aborted", executed=False)
        p["state"] = {"status": "aborted",
                      "input": {"questions": '[{"header": "H", "question": "Q?"}]'}}
        entries = baton.question_entries(p)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["text"], "Q?")
        self.assertFalse(entries[0]["pending"])

    def test_string_input_parsed(self):
        # input 全体が JSON 文字列の場合も復元する。
        import json
        p = question_part()
        p["state"] = {"status": "running",
                      "input": json.dumps({"questions": [
                          {"header": "H", "question": "Q?",
                           "options": [{"label": "A", "description": ""}]}]})}
        entries = baton.question_entries(p)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["text"], "Q?")
        self.assertTrue(entries[0]["pending"])

    def test_garbage_shapes_ignored(self):
        p = question_part()
        p["state"] = {"status": "running", "input": {"questions": "not json"}}
        self.assertEqual(baton.question_entries(p), [])
        p["state"] = {"status": "running", "input": {"questions": ["str", 42, None]}}
        self.assertEqual(baton.question_entries(p), [])
        p["state"] = {"status": "running", "input": "not json at all"}
        self.assertEqual(baton.question_entries(p), [])


class AnswerRouteTest(unittest.TestCase):
    def setUp(self):
        baton._MESSAGES_FULL_AT.clear()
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
            if method == "GET" and path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path.startswith("/api/session/ses_1/message"):
                return {"data": messages}
            if path.startswith("/api/session/ses_1/inbox"):
                return {"data": []}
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

    def test_superseded(self):
        # 質問より後にユーザーの発言があれば回答済み扱い。
        p = question_part()
        self.assertTrue(baton.question_entries(p)[0]["pending"])
        self.assertFalse(baton.question_entries(p, superseded=True)[0]["pending"])

    def test_answer_kept_for_history(self):
        # 回答済みの質問は、選択肢と回答をあとから見返せるように控えを添える。
        p = question_part(status="answered", executed=True)
        p["state"]["output"] = "A"
        entry = baton.question_entries(p)[0]
        self.assertEqual(entry["answer"], "A")
        # 出力が無ければ直後のユーザー発言を回答として控える。
        p = question_part()
        entry = baton.question_entries(p, superseded=True, next_user="B")[0]
        self.assertEqual(entry["answer"], "B")
        # 未回答の質問に回答の控えは出さない。
        entry = baton.question_entries(question_part())[0]
        self.assertEqual(entry["answer"], "")

    def test_answer_from_output_shapes(self):
        # 出力の形は版で揃わないので、文字列・辞書・JSON 文字列を拾える。
        self.assertEqual(baton.question_answer({"output": "A"}), "A")
        self.assertEqual(baton.question_answer({"output": {"answer": "A"}}), "A")
        self.assertEqual(baton.question_answer({"output": '[{"answer": "A"}]'}), "A")
        self.assertEqual(baton.question_answer({"output": {"answers": ["A", "B"]}}), "A, B")
        # 読めても回答が無い JSON は空にし、次の発言の控えに任せる。
        self.assertEqual(baton.question_answer({"output": '{"note": "x"}'}), "")
        # 出力が無ければ次の発言を使い、無ければ空。
        self.assertEqual(baton.question_answer({}, "自由回答"), "自由回答")
        self.assertEqual(baton.question_answer({}), "")
        # 長い回答は1行に切り詰める。
        self.assertTrue(baton.question_answer({"output": "x" * 500}).endswith("…"))
        self.assertLessEqual(len(baton.question_answer({"output": "x" * 500})),
                             baton.QUESTION_ANSWER_LIMIT)
        # 途中の空白は詰めて1行にする。
        self.assertEqual(baton.question_answer({"output": "A\nB  C"}), "A B C")

    def test_render_conversation_answers_question(self):
        # 会話の組み立てで、質問の直後（＝回答）の発言を控えにつける。
        assistant = assistant_msg([question_part()])
        user = {"type": "user", "id": "msg_u", "text": "A"}
        result = baton._render_conversation([assistant, user])
        questions = [m for m in result if m.get("role") == "question"]
        self.assertEqual(len(questions), 1)
        self.assertFalse(questions[0]["pending"])
        self.assertEqual(questions[0]["answer"], "A")

    def test_render_conversation_answered_without_user(self):
        # 回答済みで直後の発言が無いときはツール出力から控える。
        p = question_part(status="answered", executed=True)
        p["state"]["output"] = "B"
        result = baton._render_conversation([assistant_msg([p])])
        questions = [m for m in result if m.get("role") == "question"]
        self.assertEqual(questions[0]["answer"], "B")

    def test_list_messages_supersedes_old_question(self):
        assistant = assistant_msg([question_part()])
        user = {"type": "user", "id": "msg_u", "text": "別件を送る"}
        # API は新しい順で返す（user が最新）。
        baton.oc_request = self.fake_oc([user, assistant])
        view = self.handler().list_messages({"sessionID": ["ses_1"]})
        questions = [m for m in view["messages"] if m.get("role") == "question"]
        self.assertEqual(len(questions), 1)
        self.assertFalse(questions[0]["pending"])

    def test_list_messages_latest_question_stays_pending(self):
        user = {"type": "user", "id": "msg_u", "text": "先に送る"}
        assistant = assistant_msg([question_part()])
        baton.oc_request = self.fake_oc([assistant, user])
        view = self.handler().list_messages({"sessionID": ["ses_1"]})
        questions = [m for m in view["messages"] if m.get("role") == "question"]
        self.assertEqual(len(questions), 1)
        self.assertTrue(questions[0]["pending"])


if __name__ == "__main__":
    unittest.main()
