"""担当（リーダー）決めの排他と、担当が一時的に重なったときの二重動作の防止。"""
import datetime
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "baton"))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


POD_A = load("baton_ld_pod_a")
POD_B = load("baton_ld_pod_b")


class OneAtATimeConn:
    """同時に使われたら壊れる接続（pymysql と同じ前提）。"""

    def __init__(self):
        self.busy = False
        self.overlaps = 0
        self.queries = []

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query, params=None):
                if conn.busy:
                    conn.overlaps += 1
                    raise AttributeError("'NoneType' object has no attribute 'read'")
                conn.busy = True
                time.sleep(0.001)
                conn.queries.append(query)

            def fetchone(self):
                time.sleep(0.001)
                conn.busy = False
                return (1,)

        return Cur()

    def close(self):
        pass


class LeaderThreadTest(unittest.TestCase):
    def test_threads_never_share_the_leader_connection_at_once(self):
        conn = OneAtATimeConn()
        results = []

        def work():
            for _ in range(10):
                results.append(POD_A.become_leader())

        with mock.patch.object(POD_A, "db_enabled", return_value=True), \
                mock.patch.object(POD_A, "_db_leader_conn", return_value=conn), \
                mock.patch.object(POD_A, "_LEADER", {"db": False, "since": 0.0}):
            threads = [threading.Thread(target=work) for _ in range(6)]
            [t.start() for t in threads]
            [t.join(20) for t in threads]
        self.assertEqual(conn.overlaps, 0)
        self.assertEqual(results, [True] * 60)
        # 担当を手放して取り直していない
        self.assertEqual(sum("GET_LOCK" in q for q in conn.queries), 1)


class TwoLeadersTest(unittest.TestCase):
    """両方の pod が自分を担当だと思っている間も、定期処理は1回だけ動く。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = {}
        self.locks = {}
        guard = threading.Lock()

        def get_lock(name, timeout):
            with guard:
                # GET_LOCK と同じく、同じ接続（スレッド）からは重ねて取れる。
                lock = self.locks.setdefault(name, threading.RLock())
            if not lock.acquire(timeout=timeout):
                raise AssertionError("共有ロックを取れません: " + name)
            return True

        for name, pod in (("a", POD_A), ("b", POD_B)):
            for key, value in {
                "CONFIG_DIR": Path(tmp.name) / name,
                "SCHEDULES_FILE": Path(tmp.name) / name / "schedules.json",
                "db_enabled": lambda: True,
                "asset_get": self.store.get,
                "asset_put": lambda path, data, mode=0: self.store.__setitem__(path, bytes(data)),
                "_db_get_lock": get_lock,
                "_db_release_lock": lambda name: self.locks[name].release(),
                "_db_end": lambda ok=True: None,
                "active_sessions": lambda: set(),
                "inbox_count": lambda sid: 0,
            }.items():
                patch = mock.patch.object(pod, key, value)
                patch.start()
                self.addCleanup(patch.stop)
        self.now = datetime.datetime(2027, 1, 2, 9, 0,
                                     tzinfo=datetime.timezone(datetime.timedelta(hours=9)))

    def schedules(self):
        return json.loads(self.store["baton/schedules.json"])

    def run_both(self, items):
        POD_A.save_schedules(items)
        sent = []
        barrier = threading.Barrier(2)

        def execute(body, directory):
            sent.append(body["text"])
            time.sleep(0.05)  # 送信中にもう片方も照合する
            return {"sessionID": "ses_a"}

        def tick(pod):
            barrier.wait(5)
            pod.scheduler_tick("/work", now=self.now)

        with mock.patch.object(POD_A, "execute_prompt", side_effect=execute), \
                mock.patch.object(POD_B, "execute_prompt", side_effect=execute):
            threads = [threading.Thread(target=tick, args=(pod,)) for pod in (POD_A, POD_B)]
            [t.start() for t in threads]
            [t.join(20) for t in threads]
            # 同じ分のうちに担当が入れ替わって、もう一度照合しても送らない
            POD_B.scheduler_tick("/work", now=self.now)
            POD_A.scheduler_tick("/work", now=self.now)
        return sent

    def test_cron_is_sent_once(self):
        sent = self.run_both([{"id": "s1", "cron": "0 9 * * *", "text": "朝会"},
                              {"id": "s2", "cron": "0 10 * * *", "text": "まだ"}])
        self.assertEqual(sent, ["朝会"])
        self.assertTrue(self.schedules()[0]["lastStatus"]["ok"])

    def test_one_shot_is_sent_once(self):
        sent = self.run_both([{"id": "s1", "runAt": "2027-01-02T09:00", "text": "一回"}])
        self.assertEqual(sent, ["一回"])
        self.assertFalse(self.schedules()[0]["enabled"])

    def test_leader_crash_after_marking_does_not_resend(self):
        POD_A.save_schedules([{"id": "s1", "cron": "0 9 * * *", "text": "朝会"}])

        class Crash(BaseException):
            pass

        with mock.patch.object(POD_A, "execute_prompt", side_effect=Crash):
            with self.assertRaises(Crash):
                POD_A.scheduler_tick("/work", now=self.now)
        with mock.patch.object(POD_B, "execute_prompt") as execute:
            POD_B.scheduler_tick("/work", now=self.now)
        execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
