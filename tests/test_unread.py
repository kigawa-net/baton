import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_unread_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_unread_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}


class MessageTimeTest(unittest.TestCase):
    def test_created(self):
        self.assertEqual(mod.message_time({"time": {"created": 1234}}), 1234)

    def test_missing(self):
        self.assertEqual(mod.message_time({}), 0)
        self.assertEqual(mod.message_time(None), 0)

    def test_bad(self):
        self.assertEqual(mod.message_time({"time": {"created": "x"}}), 0)


class ListMessagesTimeTest(unittest.TestCase):
    def _run(self, messages):
        mod._MESSAGES_FULL_AT.clear()

        def fake_oc(method, path, body=None, timeout=120.0):
            return {"data": messages}

        original = mod.oc_request
        mod.oc_request = fake_oc
        try:
            return mod.Handler.list_messages(None, {"sessionID": ["ses_TEST"]})
        finally:
            mod.oc_request = original

    def test_entries_have_time(self):
        # list_messages は order=desc で受け取り、古い順に反転する。
        result = self._run([
            {"id": "m2", "type": "assistant", "time": {"created": 2000},
             "content": [{"type": "text", "text": "reply"}]},
            {"id": "m1", "type": "user", "time": {"created": 1000}, "text": "hi"},
        ])
        self.assertEqual([m["role"] for m in result["messages"]], ["user", "assistant"])
        self.assertEqual([m["time"] for m in result["messages"]], [1000, 2000])

    def test_question_inherits_time(self):
        question = {
            "type": "tool", "id": "part1", "name": "question",
            "state": {"status": "running", "input": {"questions": [
                {"header": "H", "question": "Q?", "options": [{"label": "A"}]}
            ]}},
        }
        result = self._run([
            {"id": "m1", "type": "assistant", "time": {"created": 5000},
             "content": [question]},
        ])
        self.assertEqual(len(result["messages"]), 1)
        self.assertEqual(result["messages"][0]["role"], "question")
        self.assertEqual(result["messages"][0]["time"], 5000)


if __name__ == "__main__":
    unittest.main()
