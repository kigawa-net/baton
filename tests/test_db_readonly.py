"""降格した旧 primary（読み取り専用）に残った DB 接続を、捨てて張り直す。"""
import importlib.machinery
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
loader = importlib.machinery.SourceFileLoader("baton_dbro", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_dbro", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.conn.queries.append(sql)

    def fetchone(self):
        return (1 if self.conn.read_only else 0,)


class FakeConn:
    created = []

    def __init__(self, read_only=False):
        self.read_only = read_only
        self.queries = []
        self.closed = False
        self.ping_fails = False
        FakeConn.created.append(self)

    def ping(self, reconnect=True):
        if self.ping_fails:
            raise OSError("gone")

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True


class DbReadOnlyTest(unittest.TestCase):
    def setUp(self):
        FakeConn.created = []
        self.fake_mod = types.SimpleNamespace(connect=lambda **kw: FakeConn(read_only=self.next_ro))
        self.next_ro = False
        patches = [
            mock.patch.dict(sys.modules, {"pymysql": self.fake_mod}),
            mock.patch.object(baton, "db_settings", return_value={"host": "x"}),
            mock.patch.object(baton, "_db_schema"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        baton._db_close_thread_conn()
        baton._db_close_leader_conn()
        baton._DB["schema"] = False
        self.addCleanup(baton._db_close_thread_conn)
        self.addCleanup(baton._db_close_leader_conn)

    def test_writable_connection_is_reused(self):
        first = baton._db_conn()
        baton._DB_TLS.state["ro_at"] = 0.0  # 間隔を過ぎた扱い
        self.assertIs(baton._db_conn(), first)
        self.assertFalse(first.closed)
        self.assertEqual(len(FakeConn.created), 1)

    def test_read_only_connection_is_dropped_and_reconnected(self):
        self.next_ro = False
        first = baton._db_conn()
        first.read_only = True             # 切り替えで降格した
        baton._DB_TLS.state["ro_at"] = 0.0
        second = baton._db_conn()
        self.assertTrue(first.closed)
        self.assertIsNot(second, first)
        self.assertFalse(second.read_only)

    def test_not_checked_within_interval(self):
        first = baton._db_conn()
        first.read_only = True
        baton._DB_TLS.state["ro_at"] = baton.time.monotonic()  # 直前に確認したばかり
        self.assertIs(baton._db_conn(), first)
        self.assertFalse(first.closed)

    def test_dead_connection_still_reconnects(self):
        first = baton._db_conn()
        first.ping_fails = True
        second = baton._db_conn()
        self.assertTrue(first.closed)
        self.assertIsNot(second, first)

    def test_leader_is_retaken_after_reconnect(self):
        """張り直すと接続 ID が変わり、IS_USED_LOCK = CONNECTION_ID() が偽になる。"""
        baton._LEADER.update(db=True, since=1.0)
        self.addCleanup(lambda: baton._LEADER.update(db=False, since=0.0))
        with mock.patch.object(baton, "_db_leader_alive", return_value=False), \
             mock.patch.object(baton.time, "time", return_value=5.0):
            # GET_LOCK を取り直す経路（偽の接続は (0,) を返すので False になるはず）
            self.assertFalse(baton._db_become_leader())
        self.assertFalse(baton._LEADER["db"])


if __name__ == "__main__":
    unittest.main()
