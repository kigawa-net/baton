import importlib.machinery
import importlib.util
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_dblock", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_dblock", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

DSN = {"host": "h", "port": 1, "user": "u", "password": "p", "database": "d"}


class SlowCursor:
    """execute のあいだ進入を数える（直列化されていれば最大 1）。"""

    def __init__(self, active):
        self.active = active

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.active["now"] += 1
        self.active["max"] = max(self.active["max"], self.active["now"])
        time.sleep(0.05)
        self.active["now"] -= 1

    def fetchall(self):
        return []


class FakeConn:
    def __init__(self, active):
        self.active = active

    def cursor(self):
        return SlowCursor(self.active)

    def commit(self):
        pass

    def rollback(self):
        pass


class MariaDBLockTest(unittest.TestCase):
    """共有の1本の接続はスレッドで混線させない（混線で接続が壊れるため）。"""

    def test_run_is_serialized_across_threads(self):
        store = baton.MariaDBCache(dict(DSN))
        active = {"now": 0, "max": 0}
        store.conn = FakeConn(active)  # 接続済みを装う
        errors = []

        def worker():
            try:
                store._run([("SELECT 1", None)], reads=True)
            except Exception as error:  # noqa: BLE001 - 失敗はテストで見せる
                errors.append(error)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(active["max"], 1)  # 同時に1つだけが接続を使う

    def test_connect_is_reused_under_lock(self):
        store = baton.MariaDBCache(dict(DSN))
        first = FakeConn({"now": 0, "max": 0})
        store.conn = first
        self.assertIs(store._connect(), first)  # 使い回す（張り直さない）


if __name__ == "__main__":
    unittest.main()
