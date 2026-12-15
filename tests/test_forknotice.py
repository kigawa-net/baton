import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

NOTICE = "<fork-notice>\nThis conversation is a fork.\n</fork-notice>"


class FakeOC:
    def __init__(self, inbox=None, fork_id="ses_new"):
        self.inbox = list(inbox or [])
        self.fork_id = fork_id
        self.calls = []

    def __call__(self, method, path, body=None, timeout=120):
        self.calls.append((method, path, body))
        if path.endswith("/fork"):
            return {"data": {"id": self.fork_id}}
        if path.endswith("/inbox"):
            return {"data": self.inbox}
        if method == "DELETE" and "/inbox/" in path:
            item_id = path.rsplit("/", 1)[-1]
            self.inbox = [i for i in self.inbox if i.get("id") != item_id]
            return {}
        if method == "POST" and path.endswith("/synthetic"):
            return {"data": {"id": "msg_synthetic"}}
        return {"data": []}


def notice_item(session_id="ses_new"):
    return {
        "id": "msg_fork_notice_" + session_id,
        "type": "synthetic",
        "delivery": "steer",
        "payload": {"text": NOTICE, "metadata": {}},
    }


def make_handler():
    handler = object.__new__(baton.Handler)
    handler.server = SimpleNamespace(directory="/tmp")
    return handler


class CancelForkNoticeTest(unittest.TestCase):
    def setUp(self):
        self._oc = baton.oc_request
        self._active = baton.active_sessions
        self._fetch = baton.fetch_session_messages
        baton.active_sessions = lambda: set()
        with baton.FORK_NOTICE_LOCK:
            baton.FORK_NOTICES.clear()

    def tearDown(self):
        baton.oc_request = self._oc
        baton.active_sessions = self._active
        baton.fetch_session_messages = self._fetch
        with baton.FORK_NOTICE_LOCK:
            baton.FORK_NOTICES.clear()

    def test_cancels_pending_notice_and_remembers_text(self):
        fake = FakeOC(inbox=[notice_item()])
        baton.oc_request = fake
        self.assertTrue(baton.cancel_fork_notice("ses_new"))
        deletes = [c for c in fake.calls if c[0] == "DELETE"]
        self.assertEqual(len(deletes), 1)
        self.assertIn("msg_fork_notice_ses_new", deletes[0][1])
        self.assertEqual(baton.FORK_NOTICES.get("ses_new"), NOTICE)

    def test_no_notice(self):
        baton.oc_request = FakeOC(inbox=[{"id": "other", "payload": {"text": "x"}}])
        self.assertFalse(baton.cancel_fork_notice("ses_new"))
        self.assertNotIn("ses_new", baton.FORK_NOTICES)

    def test_restore_posts_synthetic_without_resume(self):
        baton.oc_request = FakeOC(inbox=[notice_item()])
        baton.cancel_fork_notice("ses_new")
        fake = FakeOC()
        baton.oc_request = fake
        self.assertTrue(baton.restore_fork_notice("ses_new"))
        post = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/synthetic")][0]
        self.assertEqual(post[2]["text"], NOTICE)
        self.assertFalse(post[2]["resume"])
        # 2回目は何もしない（積み直し済み）。
        calls_before = len(fake.calls)
        self.assertFalse(baton.restore_fork_notice("ses_new"))
        self.assertEqual(len(fake.calls), calls_before)

    def test_restore_without_notice_is_noop(self):
        baton.oc_request = FakeOC()
        self.assertFalse(baton.restore_fork_notice("ses_new"))

    def test_fork_session_cancels_notice(self):
        fake = FakeOC(inbox=[notice_item()])
        baton.oc_request = fake
        out = make_handler().fork_session("ses_1")
        self.assertEqual(out["sessionID"], "ses_new")
        deletes = [c for c in fake.calls if c[0] == "DELETE"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(baton.FORK_NOTICES.get("ses_new"), NOTICE)

    def test_move_cancels_pending_notice(self):
        fake = FakeOC(inbox=[notice_item()])
        baton.oc_request = fake
        make_handler().move_session("ses_1", "/tmp")
        kinds = [(c[0], c[1]) for c in fake.calls]
        delete_at = next(i for i, c in enumerate(kinds) if c[0] == "DELETE")
        move_at = next(i for i, c in enumerate(kinds) if c[1].endswith("/move"))
        self.assertLess(delete_at, move_at)
        self.assertEqual(baton.FORK_NOTICES.get("ses_1"), NOTICE)

    def test_prompt_restores_notice_before_sending(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        head = source.index("def prompt(self, body):")
        body = source[head:head + 6000]
        self.assertIn("restore_fork_notice(session_id)", body)
        # 送信（/prompt）より前に積み直す。
        self.assertLess(body.index("restore_fork_notice(session_id)"), body.index("/prompt"))


if __name__ == "__main__":
    unittest.main()
