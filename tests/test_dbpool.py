"""DB 接続の境界付きプール。

1本を全スレッドで共有すると1クエリの詰まりが全体を止め（2026-12-19 の7分凍結）、
スレッドごとに常時保持すると max_user_connections（50）に当たる（v0.10.578）。
同時に開く数に上限を置き、使う間だけ借りて返す。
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
loader = importlib.machinery.SourceFileLoader("baton_dbpool", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_dbpool", loader)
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
        if self.conn.error_queue:
            raise self.conn.error_queue.pop(0)
        if self.conn.error is not None:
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
    def __init__(self):
        self.queries = []
        self.rows = []
        self.results = {}
        self.error = None
        self.error_queue = []
        self.rollback_count = 0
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
        self.rollback_count += 1

    def ping(self, reconnect=True):
        pass

    def close(self):
        self.closed = True


class ConnPoolTest(unittest.TestCase):
    def test_size_is_bounded_and_waiters_time_out(self):
        pool = baton._ConnPool(2)
        held = [pool.acquire(BlockingConn), pool.acquire(BlockingConn)]
        self.assertTrue(all(held))
        self.assertIsNone(pool.acquire(BlockingConn, timeout=0.05))
        self.assertEqual(pool.stats(), {"created": 2, "in_use": 2, "idle": 0})
        pool.release(held.pop())
        again = pool.acquire(BlockingConn, timeout=0.1)
        self.assertIsNotNone(again)
        self.assertEqual(pool.stats(), {"created": 2, "in_use": 2, "idle": 0})
        pool.release(again)
        pool.release(held.pop())
        self.assertEqual(pool.stats(), {"created": 2, "in_use": 0, "idle": 2})

    def test_discard_closes_and_frees_slot(self):
        pool = baton._ConnPool(1)
        first = pool.acquire(BlockingConn)
        pool.discard(first)
        self.assertTrue(first.closed)
        self.assertEqual(pool.stats(), {"created": 0, "in_use": 0, "idle": 0})
        second = pool.acquire(BlockingConn)
        self.assertIsNot(second, first)
        pool.release(second)

    def test_create_failure_does_not_leak_slot(self):
        pool = baton._ConnPool(1)

        def boom():
            raise RuntimeError("no")

        with self.assertRaises(RuntimeError):
            pool.acquire(boom)
        self.assertEqual(pool.stats(), {"created": 0, "in_use": 0, "idle": 0})
        conn = pool.acquire(BlockingConn)
        self.assertIsNotNone(conn)
        pool.release(conn)


class AssetPoolTest(unittest.TestCase):
    def setUp(self):
        baton._db_close_leader_conn()
        if getattr(baton._DB_TLS, "lease", None) is not None:
            baton._db_end(False)
        self.old_pool = baton._DB["pool"]
        baton._DB["pool"] = baton._ConnPool(2)
        self.created = []
        self.lock = threading.Lock()

        def connect(**kw):
            conn = BlockingConn()
            with self.lock:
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
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if getattr(baton._DB_TLS, "lease", None) is not None:
            baton._db_end(False)
        for conn in list(baton._DB["pool"]._idle):
            conn.close()
        baton._DB["pool"] = self.old_pool
        baton._DB["fail_until"] = 0.0
        baton._DB["fail_error"] = ""
        baton._db_close_leader_conn()

    def test_pool_limits_are_small_enough_for_max_user_connections(self):
        # 2 pods + ローリング中の旧 pod（最大4 pods）でも 50 を超えない。
        self.assertLessEqual(baton._DB["pool"].max_size, 3)
        self.assertLessEqual(baton.MariaDBCache({"host": "h"}).pool.max_size, 3)

    def test_slow_asset_query_does_not_block_other_threads(self):
        gate = threading.Event()
        release = threading.Event()

        def connect(**kw):
            conn = BlockingConn()
            if threading.current_thread() is not threading.main_thread():
                conn.gate = gate
                conn.gate_sql = "SELECT data"
                conn.release = release
            with self.lock:
                self.created.append(conn)
            return conn

        self.fake_pymysql.connect = connect

        def slow():
            with baton._db_lease() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT data FROM opencode_assets WHERE path=%s", ("a",))

        thread = threading.Thread(target=slow)
        thread.start()
        self.assertTrue(gate.wait(2))
        start = time.monotonic()
        self.assertIsNone(baton.asset_get("b"))
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertGreaterEqual(len(self.created), 2)
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(baton._DB["pool"].stats()["in_use"], 0)

    def test_nested_lease_reuses_connection_and_returns_it(self):
        with baton._db_lease() as outer:
            with baton._db_lease() as inner:
                self.assertIs(outer, inner)
            self.assertEqual(baton._DB["pool"].stats()["in_use"], 1)
        self.assertEqual(baton._DB["pool"].stats(),
                         {"created": 1, "in_use": 0, "idle": 1})
        with baton._db_lease() as again:
            self.assertIs(again, outer)

    def test_lease_error_discards_connection(self):
        with self.assertRaises(RuntimeError):
            with baton._db_lease() as conn:
                raise RuntimeError("boom")
        self.assertTrue(conn.closed)
        self.assertEqual(baton._DB["pool"].stats(),
                         {"created": 0, "in_use": 0, "idle": 0})

    def test_store_lock_uses_same_conn_for_get_and_release_and_returns_it(self):
        with baton._db_lease() as conn:
            conn.results = {"GET_LOCK": (1,)}
        with baton.StoreLock("history"):
            pass
        self.assertEqual(baton._DB["pool"].stats(),
                         {"created": 1, "in_use": 0, "idle": 1})
        sqls = [sql for sql, _ in conn.queries]
        self.assertTrue(any("GET_LOCK" in sql for sql in sqls))
        self.assertTrue(any("RELEASE_LOCK" in sql for sql in sqls))

    def test_connect_failure_backs_off_and_recovers(self):
        calls = {"n": 0}
        fail = {"on": True}

        def connect(**kw):
            calls["n"] += 1
            if fail["on"]:
                raise OSError("refused")
            return BlockingConn()

        self.fake_pymysql.connect = connect
        with self.assertRaises(baton.RelayError) as ctx:
            baton._db_begin()
        self.assertEqual(calls["n"], 1)
        self.assertIn("refused", str(ctx.exception))
        self.assertGreaterEqual(baton._DB["fail_until"],
                                baton.time.monotonic())
        # バックオフ中は接続を試さず、すぐ RelayError を返す。
        with self.assertRaises(baton.RelayError):
            baton._db_begin()
        self.assertEqual(calls["n"], 1)
        # 時間が経って回復していれば再試行して使える。
        baton._DB["fail_until"] = 0.0
        fail["on"] = False
        conn = baton._db_begin()
        baton._db_end()
        self.assertIsNotNone(conn)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(baton._DB["fail_until"], 0.0)

    def test_leader_connection_is_dedicated_and_shared_across_threads(self):
        def connect(**kw):
            conn = BlockingConn()
            conn.results = {"GET_LOCK": (1,), "IS_USED_LOCK": (1,)}
            with self.lock:
                self.created.append(conn)
            return conn

        self.fake_pymysql.connect = connect
        with mock.patch.object(baton, "_LEADER", {"db": False, "since": 0.0}):
            self.assertTrue(baton._db_become_leader())
        result = {}

        def check():
            result["alive"] = baton._db_leader_alive()

        thread = threading.Thread(target=check)
        thread.start()
        thread.join(5)
        self.assertTrue(result.get("alive"))
        self.assertEqual(len(self.created), 1)
        # プールとは別枠（借りている扱いにならない）。
        self.assertEqual(baton._DB["pool"].stats()["in_use"], 0)

    def test_leader_lock_retries_once_on_connection_loss(self):
        # 起動直後に GET_LOCK 中に接続が切れても（2013）、張り直して取り直す。
        def connect(**kw):
            conn = BlockingConn()
            conn.results = {"GET_LOCK": (1,), "IS_USED_LOCK": (1,)}
            if not self.created:
                conn.error_queue = [
                    Exception(2013, "Lost connection to MySQL server during query")]
            with self.lock:
                self.created.append(conn)
            return conn

        self.fake_pymysql.connect = connect
        with mock.patch.object(baton, "_LEADER", {"db": False, "since": 0.0}):
            self.assertTrue(baton._db_become_leader())
        self.assertEqual(len(self.created), 2)
        self.assertTrue(self.created[0].closed)
        self.assertFalse(self.created[1].closed)

    def test_leader_alive_reconnects_once_on_connection_loss(self):
        bad = BlockingConn()
        bad.error_queue = [ValueError("read of closed file")]
        good = BlockingConn()
        good.results = {"IS_USED_LOCK": (1,)}
        with mock.patch.object(baton, "_db_leader_conn",
                               side_effect=[bad, good]), \
                mock.patch.object(baton, "_db_close_leader_conn"):
            self.assertTrue(baton._db_leader_alive())


DSN = {"host": "h", "port": 1, "user": "u", "password": "p", "database": "d"}


class CachePoolTest(unittest.TestCase):
    def setUp(self):
        self.created = []
        self.lock = threading.Lock()
        self.factory = None

        def connect(**kw):
            return self.factory()

        fake = types.SimpleNamespace(connect=connect)
        p = mock.patch.dict(sys.modules, {"pymysql": fake})
        p.start()
        self.addCleanup(p.stop)

    def _new_store(self):
        store = baton.MariaDBCache(dict(DSN))
        store.schema_done = True
        return store

    def test_slow_query_does_not_block_other_threads_and_returns_conn(self):
        store = self._new_store()
        gate = threading.Event()
        release = threading.Event()

        def factory():
            conn = BlockingConn()
            if threading.current_thread() is not threading.main_thread():
                conn.gate = gate
                conn.gate_sql = "SLOW"
                conn.release = release
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        done = {}

        def slow():
            done["slow"] = store._run([("SELECT SLOW", None)], reads=True)

        thread = threading.Thread(target=slow)
        thread.start()
        self.assertTrue(gate.wait(2))
        start = time.monotonic()
        self.assertTrue(store._run([("INSERT X", ())]))
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertGreaterEqual(len(self.created), 2)
        self.assertEqual(store.pool.stats()["in_use"], 1)  # 遅いスレッドの1本だけ
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertIn("slow", done)
        self.assertEqual(store.pool.stats(),
                         {"created": 2, "in_use": 0, "idle": 2})

    def test_sequential_calls_reuse_connection(self):
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        self.assertTrue(store._run([("INSERT A", ())]))
        self.assertTrue(store._run([("INSERT B", ())]))
        self.assertEqual(len(self.created), 1)
        self.assertEqual(store.pool.stats(),
                         {"created": 1, "in_use": 0, "idle": 1})

    def test_error_discards_only_that_connection(self):
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            if threading.current_thread() is not threading.main_thread():
                conn.error = RuntimeError("bad")
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        # メインスレッドが1本目（正常な接続）を借りている間は、別スレッドは
        # 2本目を作ってそれで失敗する。壊れた2本目だけが捨てられる。
        first = store.pool.acquire(store._new_conn)
        self.assertIsNotNone(first)
        result = {}

        def broken():
            result["r"] = store._run([("INSERT B", ())])

        thread = threading.Thread(target=broken)
        thread.start()
        thread.join(5)
        self.assertIsNone(result.get("r"))
        self.assertEqual(len(self.created), 2)
        self.assertTrue(self.created[1].closed)
        self.assertFalse(first.closed)
        store.pool.release(first)
        store.failed_until = 0.0
        self.assertTrue(store._run([("INSERT C", ())]))
        self.assertEqual(len(self.created), 2)  # 正常だった接続を再利用

    def test_deadlock_is_retried_on_same_connection(self):
        # 2 pod の同時書き込みで出る 1213/1205 は再試行で通る。接続は捨てず、
        # キャッシュ全体を 30 秒止めない（2026-12-30 02:01 に 1 回のデッドロックで
        # 接続が破棄され、一覧・会話が 5〜7 秒遅くなった）。
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            conn.error_queue = [Exception(1213, "Deadlock"), Exception(1205, "Lock wait")]
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        self.assertTrue(store._run([("INSERT A", ())]))
        self.assertEqual(len(self.created), 1)
        self.assertEqual(self.created[0].rollback_count, 2)
        self.assertEqual(len(self.created[0].queries), 3)
        self.assertEqual(store.pool.stats(),
                         {"created": 1, "in_use": 0, "idle": 1})
        self.assertEqual(store.failed_until, 0.0)

    def test_persistent_deadlock_gives_up_and_discards(self):
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            conn.error_queue = [Exception(1213, "Deadlock") for _ in range(3)]
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        self.assertIsNone(store._run([("INSERT A", ())]))
        self.assertEqual(len(self.created), 1)
        self.assertTrue(self.created[0].closed)
        self.assertEqual(store.pool.stats(),
                         {"created": 0, "in_use": 0, "idle": 0})
        self.assertGreater(store.failed_until, time.time())

    def test_stale_connection_is_replaced_and_retried(self):
        # プールで待機中にサーバーが切った接続（2006/2013）は捨てて新しく張り直し、
        # その場でやり直す。キャッシュを30秒止めない（2026-12-30 05:57 の実測）。
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            if not self.created:
                conn.error_queue = [Exception(2006, "MySQL server has gone away")]
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        self.assertTrue(store._run([("INSERT A", ())]))
        self.assertEqual(len(self.created), 2)
        self.assertTrue(self.created[0].closed)
        self.assertFalse(self.created[1].closed)
        self.assertEqual(store.pool.stats(),
                         {"created": 1, "in_use": 0, "idle": 1})
        self.assertEqual(store.failed_until, 0.0)

    def test_persistent_connection_loss_gives_up(self):
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            conn.error_queue = [Exception(2013, "Lost connection to MySQL server")]
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        self.assertIsNone(store._run([("INSERT A", ())]))
        self.assertEqual(len(self.created), 2)
        self.assertTrue(all(c.closed for c in self.created))
        self.assertGreater(store.failed_until, time.time())

    def test_pool_is_bounded(self):
        store = self._new_store()

        def factory():
            conn = BlockingConn()
            conn.gate = threading.Event()  # acquire はできるが実行はしない
            with self.lock:
                self.created.append(conn)
            return conn

        self.factory = factory
        held = [store.pool.acquire(store._new_conn) for _ in range(3)]
        self.assertTrue(all(held))
        self.assertIsNone(store.pool.acquire(store._new_conn, timeout=0.05))
        for conn in held:
            store.pool.release(conn)
        self.assertEqual(store.pool.stats(),
                         {"created": 3, "in_use": 0, "idle": 3})


if __name__ == "__main__":
    unittest.main()
