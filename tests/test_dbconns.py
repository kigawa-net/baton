"""DB 接続をスレッドごとに分ける（1本が詰まっても他のリクエストを止めない）。

2026-12-19 00:41-00:48 に MariaDB の接続待ちで全ハンドラが7分凍結し、
2026-12-28 にも30秒規模の停止を実測した。共有接続＋全体ロックだと
1クエリの詰まりが全体に波及するため、スレッドごとに接続を分けた。
"""
import importlib.machinery
import importlib.util
import pathlib
import sys
import threading
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_dbconns", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_dbconns", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class BlockingCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.queries.append((sql, params))
        if getattr(self.conn, "error", None) is not None:
            raise self.conn.error
        if self.conn.gate is not None and self.conn.gate_sql in sql:
            self.conn.gate.set()
            self.conn.release.wait(5)

    def executemany(self, sql, params):
        self.conn.queries.append((sql, params))

    def fetchone(self):
        for key, value in self.conn.results.items():
            if key in self.conn.queries[-1][0]:
                return value
        return None

    def fetchall(self):
        return self.conn.rows


class BlockingConn:
    """接続ごとに振る舞いを変えられる擬似接続。"""

    def __init__(self):
        self.queries = []
        self.rows = []
        self.results = {}
        self.error = None
        self.gate = None
        self.gate_sql = "BLOCK"
        self.release = threading.Event()
        self.closed = False
        self.read_only = False

    def cursor(self):
        return BlockingCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def ping(self, reconnect=True):
        pass

    def close(self):
        self.closed = True


class DbAssetConcurrencyTest(unittest.TestCase):
    def setUp(self):
        baton._db_close_thread_conn()
        baton._db_close_leader_conn()
        self.created = []
        self.created_lock = threading.Lock()

        def connect(**kw):
            conn = BlockingConn()
            with self.created_lock:
                self.created.append(conn)
            return conn

        self.fake_pymysql = types.SimpleNamespace(connect=connect)
        patches = [
            mock.patch.dict(sys.modules, {"pymysql": self.fake_pymysql}),
            mock.patch.object(baton, "db_settings", return_value={"host": "h"}),
            mock.patch.object(baton, "_db_schema"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(baton._db_close_thread_conn)
        self.addCleanup(baton._db_close_leader_conn)

    def test_slow_asset_query_does_not_block_other_threads(self):
        gate = threading.Event()
        release = threading.Event()

        def connect(**kw):
            conn = BlockingConn()
            if threading.current_thread() is not threading.main_thread():
                conn.gate = gate
                conn.gate_sql = "SELECT data"
                conn.release = release
            self.created.append(conn)
            return conn

        self.fake_pymysql.connect = connect
        done = {}

        def slow():
            done["slow"] = baton.asset_get("state/a")

        thread = threading.Thread(target=slow)
        thread.start()
        self.assertTrue(gate.wait(2), "遅いクエリが始まらない")
        start = time.monotonic()
        # 別スレッドは別の接続で進める（全体ロックなら release 待ちで返らない）。
        value = baton.asset_get("state/b")
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 0.5)
        self.assertIsNone(value)
        self.assertGreaterEqual(len(self.created), 2)
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertIn("slow", done)

    def test_store_lock_uses_same_thread_conn_for_get_and_release(self):
        conn = baton._db_conn()
        conn.results = {"GET_LOCK": (1,)}
        with baton.StoreLock("history"):
            pass
        self.assertIsNotNone(conn)
        sqls = [sql for sql, _ in conn.queries]
        self.assertTrue(any("GET_LOCK" in sql for sql in sqls))
        self.assertTrue(any("RELEASE_LOCK" in sql for sql in sqls))
        self.assertEqual(len(self.created), 1)
        self.assertIs(baton._DB_TLS.conn, conn)

    def test_leader_connection_is_shared_across_threads(self):
        def connect(**kw):
            conn = BlockingConn()
            conn.results = {"GET_LOCK": (1,), "IS_USED_LOCK": (1,)}
            self.created.append(conn)
            return conn

        self.fake_pymysql.connect = connect
        with mock.patch.object(baton, "_LEADER", {"db": False, "since": 0.0}):
            self.assertTrue(baton._db_become_leader())
        # 別スレッドから確かめても、同じ接続（名前付きロックを持つ接続）を見る。
        result = {}

        def check():
            result["alive"] = baton._db_leader_alive()

        thread = threading.Thread(target=check)
        thread.start()
        thread.join(5)
        self.assertTrue(result.get("alive"))
        self.assertEqual(len(self.created), 1)

    def test_thread_cleanup_closes_thread_conn(self):
        conn = baton._db_conn()
        baton._db_thread_cleanup()
        self.assertTrue(conn.closed)


DSN = {"host": "h", "port": 1, "user": "u", "password": "p", "database": "d"}


class CacheConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.created = []
        self.created_lock = threading.Lock()
        self.factory = None

        def connect(**kw):
            return self.factory(self.created_lock, self.created)

        fake = types.SimpleNamespace(connect=connect)
        p = mock.patch.dict(sys.modules, {"pymysql": fake})
        p.start()
        self.addCleanup(p.stop)

    def test_slow_cache_query_does_not_block_other_threads(self):
        store = baton.MariaDBCache(dict(DSN))
        store.schema_done = True
        gate = threading.Event()
        release = threading.Event()

        def factory(lock, created):
            conn = BlockingConn()
            conn.gate = gate
            conn.gate_sql = "BLOCK"
            conn.release = release
            with lock:
                created.append(conn)
            return conn

        self.factory = factory
        done = {}

        def slow():
            done["slow"] = store._run([("SELECT BLOCK", None)], reads=True)

        thread = threading.Thread(target=slow)
        thread.start()
        self.assertTrue(gate.wait(2), "遅いクエリが始まらない")
        start = time.monotonic()
        self.assertTrue(store._run([("INSERT X", ())]))
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 0.5)
        self.assertGreaterEqual(len(self.created), 2)
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertIn("slow", done)
        # 同じスレッドは作った接続を使い回す。
        used = len(self.created)
        store._run([("INSERT Y", ())])
        self.assertEqual(len(self.created), used)
        store.close_thread_conn()

    def test_error_in_one_thread_drops_only_its_connection(self):
        store = baton.MariaDBCache(dict(DSN))
        store.schema_done = True

        def factory(lock, created):
            conn = BlockingConn()
            with lock:
                created.append(conn)
            return conn

        self.factory = factory
        self.assertTrue(store._run([("INSERT OK", ())]))
        main_conn = self.created[0]

        def broken():
            # このスレッドの接続だけが例外を返す。
            conn = store._thread_conn()
            conn.error = RuntimeError("broken")
            self.assertIsNone(store._run([("INSERT OK", ())]))

        thread = threading.Thread(target=broken)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(self.created), 2)
        self.assertTrue(self.created[1].closed)       # 壊れたスレッドの接続は捨てる
        self.assertFalse(main_conn.closed)            # 他のスレッドの接続は残る
        store.failed_until = 0.0                      # 30秒の休止を飛ばして確認
        self.assertTrue(store._run([("INSERT OK", ())]))
        self.assertEqual(len(self.created), 2)
        store.close_thread_conn()


class CacheLockDbTest(unittest.TestCase):
    """_CACHE_LOCK を持ったまま DB を待たない（DB が遅くても他のキャッシュ操作を止めない）。"""

    def test_session_backend_load_releases_cache_lock_during_db(self):
        gate = threading.Event()
        release = threading.Event()

        class SlowStore:
            def session_backend_load(self):
                gate.set()
                release.wait(5)
                return {"ses_a": "docs"}

        saved = dict(baton._INDEX)
        self.addCleanup(lambda: baton._INDEX.update(saved))
        baton._INDEX.update(key="", loaded=False, map={})
        with mock.patch.object(baton, "mariadb", return_value=SlowStore()):
            done = []

            def load():
                done.append(baton.session_backend_load())

            thread = threading.Thread(target=load)
            thread.start()
            self.assertTrue(gate.wait(2))
            self.assertTrue(baton._CACHE_LOCK.acquire(timeout=0.5),
                            "_CACHE_LOCK を持ったまま DB を待っている")
            baton._CACHE_LOCK.release()
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(done[0], {"ses_a": "docs"})

    def test_message_disk_put_releases_cache_lock_during_db(self):
        gate = threading.Event()
        release = threading.Event()

        class SlowStore:
            def messages_put(self, session_id, messages, now):
                gate.set()
                release.wait(5)

            def prune(self, now):
                pass

        saved_seen = dict(baton._MSG_DISK["seen"])
        saved_pending = dict(baton._MSG_DISK["pending"])
        self.addCleanup(lambda: baton._MSG_DISK.__setitem__("seen", saved_seen))
        self.addCleanup(lambda: baton._MSG_DISK.__setitem__("pending", saved_pending))
        baton._MSG_DISK["seen"] = {}
        baton._MSG_DISK["pending"] = {}
        msg = [{"id": "m1", "role": "user", "content": "hi"}]
        with mock.patch.object(baton, "mariadb", return_value=SlowStore()):
            thread = threading.Thread(
                target=baton.message_cache_disk_put, args=("ses_x", msg, True))
            thread.start()
            self.assertTrue(gate.wait(2))
            self.assertTrue(baton._CACHE_LOCK.acquire(timeout=0.5),
                            "_CACHE_LOCK を持ったまま DB を待っている")
            baton._CACHE_LOCK.release()
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
