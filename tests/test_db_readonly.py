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
        self.ping_args = []
        FakeConn.created.append(self)

    def ping(self, reconnect=False):
        self.ping_args.append(reconnect)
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
        self.old_pool = baton._DB["pool"]
        baton._DB["pool"] = baton._ConnPool(2)
        baton._db_close_leader_conn()
        baton._DB["schema"] = False
        baton._DB["fail_until"] = 0.0
        baton._DB["fail_error"] = ""
        patches = [
            mock.patch.dict(sys.modules, {"pymysql": self.fake_mod}),
            mock.patch.object(baton, "db_settings", return_value={"host": "x"}),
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

    def _lease(self):
        return baton._db_begin()

    def test_ping_does_not_request_deprecated_reconnect(self):
        # 経死した接続はプールが捨てて張り直すので、pymysql の非推奨な
        # reconnect=True は使わない（毎回 DeprecationWarning がログを埋める）。
        first = self._lease()
        baton._db_end()
        self.assertEqual(first.ping_args, [False])

    def test_writable_connection_is_reused(self):
        first = self._lease()
        baton._db_end()
        second = self._lease()
        baton._db_end()
        self.assertIs(second, first)
        self.assertFalse(first.closed)
        self.assertEqual(len(FakeConn.created), 1)
        stats = baton._DB["pool"].stats()
        self.assertEqual((stats["created"], stats["in_use"], stats["idle"]), (1, 0, 1))

    def test_read_only_connection_is_dropped_and_reconnected(self):
        first = self._lease()
        baton._db_end()
        first.read_only = True             # 切り替えで降格した
        first._baton_ro_at = 0.0           # 間隔を過ぎた扱い
        second = self._lease()
        baton._db_end()
        self.assertTrue(first.closed)
        self.assertIsNot(second, first)
        self.assertFalse(second.read_only)
        self.assertEqual(len(FakeConn.created), 2)

    def test_not_checked_within_interval(self):
        first = self._lease()
        baton._db_end()
        first.read_only = True
        first._baton_ro_at = baton.time.monotonic()  # 直前に確認したばかり
        second = self._lease()
        baton._db_end()
        self.assertIs(second, first)
        self.assertFalse(first.closed)

    def test_dead_connection_still_reconnects(self):
        first = self._lease()
        baton._db_end()
        first.ping_fails = True
        second = self._lease()
        baton._db_end()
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
