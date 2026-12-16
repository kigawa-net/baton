import importlib.machinery
import importlib.util
import io
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("baton_under_test", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_under_test", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


def make_handler():
    h = baton.Handler.__new__(baton.Handler)
    return h


class AnswerQuestionLight(unittest.TestCase):
    body = {"sessionID": "ses_abc123", "callID": "call1", "label": "はい"}

    def run_route(self, views):
        h = make_handler()
        calls = []

        def fake_list(query):
            calls.append(query)
            return views[len(calls) - 1]

        h.list_messages = fake_list
        h.prompt = lambda body: {"sessionID": body["sessionID"], "itemID": "i1"}
        return h, calls

    def test_uses_tail_first_and_stops(self):
        view = {"messages": [{"role": "question", "id": "call1", "pending": True}]}
        h, calls = self.run_route([view])
        out = h.answer_question_route(self.body)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].get("tail"), ["1"])
        self.assertEqual(out["itemID"], "i1")

    def test_falls_back_to_full_when_not_in_tail(self):
        empty = {"messages": []}
        full = {"messages": [{"role": "question", "id": "call1", "pending": True}]}
        h, calls = self.run_route([empty, full])
        h.answer_question_route(self.body)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("tail", calls[1])

    def test_not_found_is_404(self):
        h, _ = self.run_route([{"messages": []}, {"messages": []}])
        with self.assertRaises(baton.RelayError) as cm:
            h.answer_question_route(self.body)
        self.assertEqual(cm.exception.status, 404)

    def test_answered_is_409(self):
        view = {"messages": [{"role": "question", "id": "call1", "pending": False}]}
        h, _ = self.run_route([view])
        with self.assertRaises(baton.RelayError) as cm:
            h.answer_question_route(self.body)
        self.assertEqual(cm.exception.status, 409)


class SlowRequestLog(unittest.TestCase):
    def log(self, elapsed):
        h = make_handler()
        h._request_started = 100.0
        h.log_date_time_string = lambda: "T"
        buf = io.StringIO()
        with mock.patch.object(baton.time, "monotonic", return_value=100.0 + elapsed), \
                mock.patch.object(sys, "stderr", buf):
            h.log_message('"%s" %s %s', "GET /x HTTP/1.1", "200", "-")
        return buf.getvalue()

    def test_fast_has_no_suffix(self):
        self.assertNotIn("遅い", self.log(0.2))

    def test_slow_has_duration(self):
        self.assertIn("(47.5s 遅い)", self.log(47.5))


if __name__ == "__main__":
    unittest.main()
