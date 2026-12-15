"""MariaDB（共有ストア）モードのテスト。実 DB は使わず、接続を偽物に差し替える。"""

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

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


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((sql, params))
        s = " ".join(sql.split())
        if s.startswith("CREATE TABLE"):
            self._row = None
        elif s.startswith("SELECT body FROM"):
            self._row = ((self.conn.rows.get(params[0]),) if params[0] in self.conn.rows else None)
        elif s.startswith("INSERT INTO"):
            self.conn.rows[params[0]] = params[1]
            self._row = None
        elif s.startswith("SELECT GET_LOCK"):
            self._row = (1 if self.conn.locks_enabled else 0,)
        elif s.startswith("SELECT RELEASE_LOCK"):
            self._row = (1,)
        elif s.startswith("SELECT IS_USED_LOCK"):
            self._row = (1 if self.conn.locks_enabled else 0,)
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self):
        self.rows = {}
        self.calls = []
        self.locks_enabled = True
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def ping(self, reconnect=False):
        return True

    def close(self):
        self.closed = True


class DbTest(unittest.TestCase):
    def setUp(self):
        self.orig_env = os.environ.get("BATON_DB_HOST")
        os.environ["BATON_DB_HOST"] = "db.example"
        self.orig_conn = baton._db_conn
        self.conn = FakeConn()
        baton._db_conn = lambda: self.conn
        baton._DB.update(conn=self.conn, schema=True)
        self.orig_leader = dict(baton._LEADER)
        baton._LEADER.update(handle=None, local=False, db=False, since=0.0)
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        baton._db_conn = self.orig_conn
        baton._DB.update(conn=None, schema=False)
        baton._LEADER.clear()
        baton._LEADER.update(self.orig_leader)
        if self.orig_env is None:
            os.environ.pop("BATON_DB_HOST", None)
        else:
            os.environ["BATON_DB_HOST"] = self.orig_env
        self.tmp.cleanup()

    def path(self, name):
        return Path(self.tmp.name) / name

    def test_enabled(self):
        self.assertTrue(baton.db_enabled())
        os.environ.pop("BATON_DB_HOST")
        self.assertFalse(baton.db_enabled())

    def test_put_get_roundtrip(self):
        self.assertIs(baton.db_get("missing"), baton._DB_MISSING)
        baton.db_put("name", {"a": [1, 2], "b": "日本語"})
        self.assertEqual(baton.db_get("name"), {"a": [1, 2], "b": "日本語"})

    def test_doc_read_imports_file_once(self):
        path = self.path("schedules.json")
        path.write_text(json.dumps([{"id": "sch_1"}]), encoding="utf-8")
        self.assertEqual(baton.doc_read("schedules", path, list), [{"id": "sch_1"}])
        # ファイルを書き換えても、DB 側が正になる（再取り込みしない）。
        path.write_text(json.dumps([{"id": "sch_2"}]), encoding="utf-8")
        self.assertEqual(baton.doc_read("schedules", path, list), [{"id": "sch_1"}])

    def test_doc_read_imports_empty_once(self):
        path = self.path("backends.json")
        self.assertEqual(baton.doc_read("backends", path, dict), {})
        # 空でも DB に保存するので、あとからファイルが現れても取り込まない。
        path.write_text(json.dumps({"backends": [{"name": "x"}]}), encoding="utf-8")
        self.assertEqual(baton.doc_read("backends", path, dict), {})

    def test_doc_write_does_not_touch_file(self):
        path = self.path("history.json")
        baton.doc_write("history", path, {"ses_1": {"entries": ["x"]}})
        self.assertFalse(path.exists())
        self.assertEqual(baton.db_get("history"), {"ses_1": {"entries": ["x"]}})

    def test_store_lock_takes_db_lock(self):
        with baton.StoreLock("schedules"):
            pass
        sqls = [call[0] for call in self.conn.calls]
        self.assertTrue(any("GET_LOCK" in sql for sql in sqls))
        self.assertTrue(any("RELEASE_LOCK" in sql for sql in sqls))

    def test_store_lock_raises_when_not_acquired(self):
        self.conn.locks_enabled = False
        with self.assertRaises(baton.RelayError):
            with baton.StoreLock("schedules"):
                pass

    def test_leader_uses_db(self):
        self.assertTrue(baton.become_leader())
        self.assertTrue(baton.is_leader())
        # 次の周期でも同じ接続でロックを持っていると確認できれば True のまま。
        self.assertTrue(baton.become_leader())

    def test_leader_is_follower_when_lock_taken(self):
        self.conn.locks_enabled = False
        self.assertFalse(baton.become_leader())
        self.assertFalse(baton.is_leader())

    def test_export_state(self):
        baton.db_put("schedules", [{"id": "sch_1"}])
        baton.db_put("backends", {"backends": []})
        target, written = baton.export_state(str(Path(self.tmp.name) / "out"))
        self.assertIn("schedules.json", written)
        self.assertIn("backends.json", written)
        data = json.loads((Path(target) / "schedules.json").read_text(encoding="utf-8"))
        self.assertEqual(data, [{"id": "sch_1"}])

    def test_export_state_requires_db(self):
        os.environ.pop("BATON_DB_HOST")
        with self.assertRaises(baton.RelayError):
            baton.export_state(self.tmp.name)


if __name__ == "__main__":
    unittest.main()
