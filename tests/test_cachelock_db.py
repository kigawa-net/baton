"""_CACHE_LOCK を持ったまま DB を待たない。

キャッシュ用 DB への読み書きは _CACHE_LOCK の外で行う。ロックを持ったまま
DB を待つと、1回の遅いクエリで会話の保存など他のキャッシュ操作まで止まる。
"""
import importlib.machinery
import importlib.util
import pathlib
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_cachelock", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_cachelock", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


def _lock_free(timeout=0.5):
    """_CACHE_LOCK をすぐ取れるか（誰かが抱えたまま DB を待っていないか）。"""
    got = baton._CACHE_LOCK.acquire(timeout=timeout)
    if got:
        baton._CACHE_LOCK.release()
    return got


class CacheLockDbTest(unittest.TestCase):
    def setUp(self):
        saved_index = dict(baton._INDEX)
        saved_seen = dict(baton._MSG_DISK["seen"])
        saved_pending = dict(baton._MSG_DISK["pending"])
        saved_backend = dict(baton.SESSION_BACKEND)
        self.addCleanup(lambda: baton._INDEX.update(saved_index))
        self.addCleanup(lambda: baton._MSG_DISK.__setitem__("seen", saved_seen))
        self.addCleanup(lambda: baton._MSG_DISK.__setitem__("pending", saved_pending))
        self.addCleanup(lambda: (baton.SESSION_BACKEND.clear(),
                                 baton.SESSION_BACKEND.update(saved_backend)))
        baton._INDEX.update(key="", loaded=False, map={})
        baton._MSG_DISK["seen"] = {}
        baton._MSG_DISK["pending"] = {}

    def test_session_backend_load_releases_cache_lock_during_db(self):
        gate = threading.Event()
        release = threading.Event()

        class SlowStore:
            def session_backend_load(self):
                gate.set()
                release.wait(5)
                return {"ses_a": "docs"}

        with mock.patch.object(baton, "mariadb", return_value=SlowStore()):
            done = []
            thread = threading.Thread(
                target=lambda: done.append(baton.session_backend_load()))
            thread.start()
            self.assertTrue(gate.wait(2))
            self.assertTrue(_lock_free(), "_CACHE_LOCK を持ったまま DB を待っている")
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(done[0], {"ses_a": "docs"})

    def test_session_backend_load_keeps_loaded_map(self):
        calls = []

        class Store:
            def session_backend_load(self):
                calls.append(1)
                return {"ses_a": "docs"}

            def session_backend_note(self, session_id, backend):
                calls.append((session_id, backend))

        with mock.patch.object(baton, "mariadb", return_value=Store()):
            self.assertEqual(baton.session_backend_load(), {"ses_a": "docs"})
            self.assertEqual(baton.session_backend_load(), {"ses_a": "docs"})
            self.assertEqual(calls, [1])  # 2回目はメモリから
            baton.session_backend_note("ses_b", "docs")
            self.assertEqual(calls, [1, ("ses_b", "docs")])

    def test_session_backend_note_releases_cache_lock_during_db(self):
        gate = threading.Event()
        release = threading.Event()

        class SlowStore:
            def session_backend_load(self):
                return {}

            def session_backend_note(self, session_id, backend):
                gate.set()
                release.wait(5)

        with mock.patch.object(baton, "mariadb", return_value=SlowStore()):
            thread = threading.Thread(
                target=baton.session_backend_note, args=("ses_x", "docs"))
            thread.start()
            self.assertTrue(gate.wait(2))
            self.assertTrue(_lock_free(), "_CACHE_LOCK を持ったまま DB を待っている")
            self.assertEqual(baton._INDEX["map"].get("ses_x"), "docs")
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_message_disk_put_releases_cache_lock_during_db(self):
        gate = threading.Event()
        release = threading.Event()
        written = []

        class SlowStore:
            def messages_put(self, session_id, messages, now):
                written.append((session_id, messages, now))
                gate.set()
                release.wait(5)

            def prune(self, now):
                pass

        msg = [{"id": "m1", "role": "user", "content": "hi"}]
        with mock.patch.object(baton, "mariadb", return_value=SlowStore()):
            thread = threading.Thread(
                target=baton.message_cache_disk_put, args=("ses_x", msg, True))
            thread.start()
            self.assertTrue(gate.wait(2))
            self.assertTrue(_lock_free(), "_CACHE_LOCK を持ったまま DB を待っている")
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(written[0][0], "ses_x")
        self.assertEqual(len(written), 1)

    def test_message_disk_flush_releases_cache_lock_during_db(self):
        gate = threading.Event()
        release = threading.Event()
        calls = []

        class SlowStore:
            def messages_put(self, session_id, messages, now):
                calls.append(session_id)
                gate.set()
                release.wait(5)

            def prune(self, now):
                pass

        msg = [{"id": "m1", "role": "user", "content": "hi"}]
        baton._MSG_DISK["pending"]["ses_p"] = {
            "messages": msg, "sig": (1, "m1", 0, 1), "at": 1.0}
        with mock.patch.object(baton, "mariadb", return_value=SlowStore()):
            thread = threading.Thread(target=baton.message_cache_disk_flush)
            thread.start()
            self.assertTrue(gate.wait(2))
            self.assertTrue(_lock_free(), "_CACHE_LOCK を持ったまま DB を待っている")
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(calls, ["ses_p"])
        self.assertNotIn("ses_p", baton._MSG_DISK["pending"])


if __name__ == "__main__":
    unittest.main()
