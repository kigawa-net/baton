"""停止中（コールドスリープ）でも会話を読めるようにするディスクキャッシュ。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # 同梱の pymysql を import できるように
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # fake_cache
loader = importlib.machinery.SourceFileLoader("baton_offline", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_offline", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

import fake_cache  # noqa: E402 - baton の読み込みの後

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw"},
    ],
}

MESSAGES = [
    {"id": "m2", "type": "assistant", "time": {"created": 2000},
     "content": [{"type": "text", "text": "最新の返事"}]},
    {"id": "m1", "type": "user", "time": {"created": 1000},
     "text": "こんにちは", "payload": {"text": "こんにちは", "files": []}},
]


class OfflineBase(unittest.TestCase):
    # 保存先の擬似物を使う（MariaDB に繋がってはいけない）。
    use_store = True

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.cfgdir = pathlib.Path(self.d.name) / "cfg"
        self.cfgdir.mkdir()
        self.backends = self.cfgdir / "backends.json"
        self.backends.write_text(json.dumps(CFG), encoding="utf-8")
        self.db = self.cfgdir / "cache.db"
        self.store = fake_cache.FakeCacheStore(baton)
        patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.backends),
            mock.patch.object(baton, "CONFIG_DIR", self.cfgdir),
            mock.patch.object(baton, "CACHE_DB_FILE", self.db),
            mock.patch.object(baton, "load_config", return_value={}),
            # kubectl が使える環境では Secret から本物の接続先が取れてしまうので、
            # テストは必ず接続先なし（＝保存先の擬似物）に落とす。
            mock.patch.object(baton, "cache_dsn", return_value=None),
        ]
        if self.use_store:
            # 保存先は本物の MariaDBCache の代わりに dict の擬似物。
            # backends.json が設定外のときは本物と同じく無効（_cache_db_enabled）。
            patches.append(mock.patch.object(
                baton, "mariadb",
                side_effect=lambda: self.store if baton._cache_db_enabled() else None))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton._MSG_DISK["seen"].clear()
        baton._MSG_DISK["pending"].clear()
        baton._MSG_DISK["pruned"] = 0.0
        baton._COLDSTART_CONF.update(at=0.0, value=None)
        baton.SESSION_BACKEND.clear()
        baton.SESSION_BACKEND["ses_a"] = "b"
        baton._INDEX.update(key=None, loaded=False, map={})
        baton._MARIADB_STORE.update(at=0.0, store=None, enabled=None)
        baton._MARIADB_CONF.update(at=0.0, dsn=None)
        baton._cache_store_reset()


class DiskCacheTest(OfflineBase):
    def test_roundtrip(self):
        baton.message_cache_disk_put("ses_a", MESSAGES)
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual([m["id"] for m in got["messages"]], ["m2", "m1"])
        self.assertTrue(got["at"] > 0)
        self.assertIn("ses_a", self.store._messages)

    def test_missing_is_none(self):
        self.assertIsNone(baton.message_cache_disk_get("ses_zzz"))

    def test_keeps_more_than_100_sessions(self):
        # 稼働中のセッションを見るたびに書き込まれても、停止中 pod の
        # 保存分が 100 件の上限で押し出されないようにする（v0.10.552）。
        for i in range(101):
            message = dict(MESSAGES[0], id="m%d" % i)
            baton.message_cache_disk_put("ses_%03d" % i, [message])
        self.assertEqual(len(self.store._messages), 101)

    def test_trim_long_text_and_cap_count(self):
        long_text = "x" * 20000
        messages = [{"id": "m%d" % i, "type": "assistant", "time": {"created": i},
                     "content": [{"type": "text", "text": long_text}]}
                    for i in range(200, 0, -1)]
        baton.message_cache_disk_put("ses_a", messages)
        got = baton.message_cache_disk_get("ses_a")
        self.assertLessEqual(len(got["messages"]), baton.MESSAGE_DISK_MAX)
        text = got["messages"][0]["content"][0]["text"]
        self.assertLessEqual(len(text), baton.MESSAGE_DISK_TEXT + 10)
        self.assertIn("省略", text)

    def test_not_written_for_other_backends_file(self):
        other = pathlib.Path(self.d.name) / "other.json"
        other.write_text(json.dumps(CFG), encoding="utf-8")
        with mock.patch.object(baton, "BACKENDS_FILE", other):
            baton.message_cache_disk_put("ses_a", MESSAGES)
            self.assertIsNone(baton.message_cache_disk_get("ses_a"))
        self.assertIsNone(baton.message_cache_disk_get("ses_a"))

    def test_throttled_writes_are_flushed(self):
        baton.message_cache_disk_put("ses_a", MESSAGES)
        updated = [dict(MESSAGES[0], content=[{"type": "text", "text": "追記"}])] + MESSAGES[1:]
        baton.message_cache_disk_put("ses_a", updated)   # 60秒以内なので即書きはしない
        self.assertEqual(baton._MSG_DISK["pending"].keys(), {"ses_a"})
        # 間引き中でも保留分を返す（表示が最大60秒古いままにならない）。
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual(got["messages"][0]["content"][0]["text"], "追記")
        baton.message_cache_disk_flush()                # それでも後から書く
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual(got["messages"][0]["content"][0]["text"], "追記")
        self.assertEqual(baton._MSG_DISK["pending"], {})

    def test_get_merges_pending_with_older_db_rows(self):
        # 保留分（新しい）と DB にだけある古い分を合わせて返す。
        older = [{"id": "m0", "type": "user", "time": {"created": 500},
                  "text": "古い", "payload": {"text": "古い", "files": []}}]
        baton.message_cache_disk_put("ses_a", older + MESSAGES)
        updated = [dict(MESSAGES[0], id="m3", time={"created": 3000},
                        content=[{"type": "text", "text": "新しい返事"}])] + MESSAGES
        baton.message_cache_disk_put("ses_a", updated)   # 間引き → 保留
        got = baton.message_cache_disk_get("ses_a")
        ids = [m["id"] for m in got["messages"]]
        self.assertEqual(ids, ["m3", "m2", "m1", "m0"])   # 新しい順、重複なし
        self.assertEqual(got["messages"][0]["content"][0]["text"], "新しい返事")
        self.assertGreater(got["at"], 0)

    def test_pending_is_trimmed_like_db(self):
        # 保留分は未保存の生メッセージ。保存時と同じ文字数上限を掛ける。
        long_text = "x" * 20000
        baton.message_cache_disk_put("ses_a", MESSAGES)
        fat = [dict(MESSAGES[0], content=[{"type": "text", "text": long_text}])] + MESSAGES[1:]
        baton.message_cache_disk_put("ses_a", fat)       # 間引き → 保留
        got = baton.message_cache_disk_get("ses_a")
        text = got["messages"][0]["content"][0]["text"]
        self.assertLessEqual(len(text), baton.MESSAGE_DISK_TEXT + 10)
        self.assertIn("省略", text)

    def test_flush_keeps_content_unchanged_out(self):
        baton.message_cache_disk_put("ses_a", MESSAGES)
        baton._MSG_DISK["seen"]["ses_a"]["at"] = 0      # 間引き中とみなす
        baton.message_cache_disk_put("ses_a", MESSAGES)  # 内容は同じ
        self.assertEqual(baton._MSG_DISK["pending"], {})
        baton.message_cache_disk_flush()
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual(got["messages"][0]["id"], "m2")

    def test_force_write_ignores_interval(self):
        baton.message_cache_disk_put("ses_a", MESSAGES)
        updated = [dict(MESSAGES[0], content=[{"type": "text", "text": "追記"}])] + MESSAGES[1:]
        baton.message_cache_disk_put("ses_a", updated, force=True)
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual(got["messages"][0]["content"][0]["text"], "追記")
        self.assertEqual(baton._MSG_DISK["pending"], {})

    def test_flush_before_sleep_saves_latest(self):
        # 停止直前: 誰も開いていない間に届いた返事を取り直して保存する。
        baton.message_cache_disk_put("ses_a", MESSAGES)
        latest = [dict(MESSAGES[0], id="m3", time={"created": 3000},
                       content=[{"type": "text", "text": "眠る直前の返事"}])] + MESSAGES
        with mock.patch.object(baton, "load_backends",
                               return_value={"default": "b",
                                             "backends": {"b": CFG["backends"][1]},
                                             "order": ["b"]}), \
                mock.patch.object(baton, "_oc_request_to") as oc:
            oc.side_effect = [
                {"data": [{"id": "ses_a"}]},
                {"data": latest},
            ]
            self.assertEqual(baton.coldstart_flush_messages("b"), 1)
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual(got["messages"][0]["content"][0]["text"], "眠る直前の返事")

    def test_flush_before_stop_saves_many_sessions(self):
        # 停止前の保存は直近 10 件ではなく 50 件まで（停止中に開いても
        # 保存分があるチャットを増やす）。上限時間を超えたら打ち切る。
        seen_limits = []

        def fake(conn, method, path, body=None, timeout=1):
            if path.startswith("/api/session?"):
                seen_limits.append(path)
                return {"data": [{"id": "ses_%02d" % i} for i in range(20)]}
            return {"data": [MESSAGES[0]]}

        with mock.patch.object(baton, "load_backends",
                               return_value={"default": "b", "order": ["b"],
                                             "backends": {"b": CFG["backends"][1]}}), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            saved = baton.coldstart_flush_messages("b")
        self.assertEqual(saved, 20)
        self.assertIn("limit=50", seen_limits[0])
        self.assertIsNotNone(baton.message_cache_disk_get("ses_00"))
        self.assertIsNotNone(baton.message_cache_disk_get("ses_19"))

    def test_flush_before_stop_respects_budget(self):
        clock = {"now": 0.0}

        def fake(conn, method, path, body=None, timeout=1):
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_%02d" % i} for i in range(5)]}
            clock["now"] += 20.0
            return {"data": [MESSAGES[0]]}

        with mock.patch.object(baton, "load_backends",
                               return_value={"default": "b", "order": ["b"],
                                             "backends": {"b": CFG["backends"][1]}}), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake), \
                mock.patch.object(baton.time, "time", side_effect=lambda: clock["now"]):
            saved = baton.coldstart_flush_messages("b")
        self.assertEqual(saved, 1)


class MariaDBStoreTest(OfflineBase):
    # mariadb() 自身の挙動を試すので擬似保存先は使わない。
    use_store = False

    def test_no_dsn_is_retried_later(self):
        baton._MARIADB_STORE.update(at=0.0, store=None, enabled=None)
        with mock.patch.object(baton, "cache_dsn", return_value=None):
            self.assertIsNone(baton.mariadb())
        # 接続先が無い間は kubectl を叩き直さない（後で探し直す）。
        self.assertGreater(baton._MARIADB_STORE["at"], time.time())
        self.assertIsNone(baton.mariadb())

    def test_store_is_created_once_when_dsn_exists(self):
        baton._MARIADB_STORE.update(at=0.0, store=None, enabled=None)
        dsn = {"host": "h", "port": 3306, "database": "d", "user": "u", "password": "p"}
        with mock.patch.object(baton, "cache_dsn", return_value=dsn):
            store = baton.mariadb()
        self.assertIsInstance(store, baton.MariaDBCache)
        self.assertIs(store, baton.mariadb())


class FakeCursor:
    """execute に複数行を渡すと失敗する実際の pymysql の動きを写す擬似カーソル。"""

    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        if isinstance(params, list):
            raise AssertionError("複数行は executemany で渡すこと: " + sql[:60])
        self.log.append(("one", sql, params))
        return 1

    def executemany(self, sql, params):
        self.log.append(("many", sql, params))
        return len(params or [])

    def fetchall(self):
        return []


class FakeConn:
    def __init__(self):
        self.log = []
        self.commits = 0

    def cursor(self):
        return FakeCursor(self.log)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class MariaDBWriteTest(OfflineBase):
    """一覧・会話の保存が MariaDB で失敗していないこと（実機は無いため擬似接続）。"""

    def _store(self):
        store = baton.MariaDBCache(
            {"host": "h", "port": 3306, "database": "d", "user": "u", "password": "p"})
        store.schema_done = True
        store.conn = FakeConn()
        return store

    def test_put_sessions_uses_executemany(self):
        store = self._store()
        store.put_sessions("b", [{"id": "ses_a", "time": {"updated": 1}},
                                 {"id": "ses_b", "time": {"updated": 2}}])
        self.assertEqual([kind for kind, _, _ in store.conn.log][0], "many")
        self.assertEqual(store.conn.commits, 1)

    def test_messages_put_uses_executemany(self):
        store = self._store()
        store.messages_put("ses_a", MESSAGES, 10)
        kinds = [kind for kind, _, _ in store.conn.log]
        self.assertEqual(kinds[0], "many")
        self.assertEqual(store.conn.commits, 1)

    def test_messages_put_accepts_trimmed_pairs(self):
        # 実際の書き込みは _stored_messages() の出力（(message, payload) の組、
        # 文字数上限で切り詰めたもの）を渡す。dict だけを見ると全件捨てられ
        # MariaDB に一行も入らなかった（v0.10.330 から潜んだ不具合。SQLite が
        # 拾っていたため気づけず、2026-12-21 に会話が更新されないのを確認）。
        store = self._store()
        store.messages_put("ses_a", baton._stored_messages(MESSAGES), 10)
        rows = store.conn.log[0][2]
        self.assertEqual([row[1] for row in rows], ["m2", "m1"])
        self.assertEqual(store.conn.commits, 1)

    def test_single_row_and_reads_use_execute(self):
        store = self._store()
        store.session_backend_note("ses_a", "b")
        # 対応の upsert・上限の掃除・gone の印の解除（v0.10.562）の3本。
        self.assertEqual([kind for kind, _, _ in store.conn.log], ["one", "one", "one"])


class SqliteMigrationTest(OfflineBase):
    """旧 cache.db（SQLite）を MariaDB へ一度だけ移す経路（移行期間中だけ残す）。"""

    # 旧 SQLite のスキーマ。移行の相手なので、ここに写しておく。
    LEGACY_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  backend TEXT NOT NULL, id TEXT NOT NULL, updated INTEGER NOT NULL DEFAULT 0,
  payload TEXT NOT NULL, PRIMARY KEY (backend, id));
CREATE TABLE IF NOT EXISTS projects (
  backend TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
  PRIMARY KEY (backend, id));
CREATE TABLE IF NOT EXISTS session_backend (
  session_id TEXT PRIMARY KEY, backend TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages (
  session_id TEXT NOT NULL, id TEXT NOT NULL, created INTEGER NOT NULL DEFAULT 0,
  payload TEXT NOT NULL, PRIMARY KEY (session_id, id));
CREATE TABLE IF NOT EXISTS message_at (
  session_id TEXT PRIMARY KEY, at INTEGER NOT NULL DEFAULT 0);
"""

    def _write_legacy_db(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.executescript(self.LEGACY_SCHEMA)
            conn.execute(
                "INSERT INTO sessions(backend, id, updated, payload) VALUES(?,?,?,?)",
                ("b", "ses_a", 5,
                 json.dumps({"id": "ses_a", "title": "T", "time": {"updated": 5}})))
            conn.execute("INSERT INTO projects(backend, id, payload) VALUES(?,?,?)",
                         ("b", "prj_1", json.dumps({"id": "prj_1", "name": "P"})))
            conn.execute("INSERT INTO session_backend(session_id, backend, seen) VALUES(?,?,?)",
                         ("ses_a", "b", 1))
            for message in MESSAGES:
                conn.execute(
                    "INSERT INTO messages(session_id, id, created, payload) VALUES(?,?,?,?)",
                    ("ses_a", message["id"], message["time"]["created"],
                     json.dumps(message, ensure_ascii=False)))
            conn.execute("INSERT INTO message_at(session_id, at) VALUES(?,?)", ("ses_a", 10))
            conn.commit()
        finally:
            conn.close()

    def test_sqlite_rows_move_to_mariadb(self):
        self._write_legacy_db()
        self.assertTrue(self.db.is_file())

        class FakeDB:
            def __init__(self):
                self.calls = []

            def _run(self, statements, reads=False):
                self.calls.append(statements)
                return True

        fake = FakeDB()
        baton._sqlite_to_mariadb(fake)
        # 5 テーブルぶん移り、移し終えた元の DB は開き直せないよう名前が変わる。
        self.assertEqual(len(fake.calls), 5)
        message_rows = fake.calls[3][0][1]
        self.assertEqual([row[1] for row in message_rows], ["m2", "m1"])
        self.assertFalse(self.db.exists())
        self.assertTrue(pathlib.Path(str(self.db) + ".migrated").exists())

    def test_migration_failure_keeps_file(self):
        self._write_legacy_db()

        class BrokenDB:
            def _run(self, statements, reads=False):
                return None

        baton._sqlite_to_mariadb(BrokenDB())
        self.assertTrue(self.db.exists())


class ListMessagesOfflineTest(OfflineBase):
    def setUp(self):
        super().setUp()
        baton.message_cache_disk_put("ses_a", MESSAGES)
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=str(self.d.name))
        p = mock.patch.object(baton, "active_session_ids", return_value=set())
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(baton, "session_inbox", side_effect=baton.RelayError("down", 503))
        p.start()
        self.addCleanup(p.stop)

    def test_falls_back_to_disk_cache(self):
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["100"]})
        self.assertTrue(out["offline"])
        self.assertEqual([m["role"] for m in out["messages"]],
                         ["user", "assistant"])
        self.assertEqual(out["messages"][1]["text"], "最新の返事")

    def test_tail_also_uses_cache(self):
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["50"],
                                              "tail": ["1"]})
        self.assertTrue(out["offline"])
        self.assertTrue(out["messages"])

    def test_waking_with_cache_serves_cache(self):
        error = baton.RelayError("起動中", 503, {"waking": True})
        with mock.patch.object(baton, "oc_request", side_effect=error):
            out = self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["100"]})
        self.assertTrue(out["offline"])
        self.assertTrue(out["waking"])
        self.assertTrue(out["messages"])

    def test_waking_without_cache_is_not_hidden(self):
        error = baton.RelayError("起動中", 503, {"waking": True})
        with mock.patch.object(baton, "oc_request", side_effect=error):
            with self.assertRaises(baton.RelayError) as caught:
                self.handler.list_messages({"sessionID": ["ses_nocache"], "limit": ["100"]})
        self.assertTrue(caught.exception.extra.get("waking"))

    def test_cold_backend_without_cache_is_empty_but_offline(self):
        baton.SESSION_BACKEND["ses_none"] = "b"
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages({"sessionID": ["ses_none"], "limit": ["100"]})
        self.assertTrue(out["offline"])
        self.assertEqual(out["messages"], [])
        self.assertEqual(out["cachedAt"], 0)

    def test_asleep_serves_cache_without_upstream(self):
        # 停止中と分かっている backend の表示取得は接続を試さず即返す
        # （endpoint の無い Service への接続が数秒黙ることがある）。
        with mock.patch.object(baton, "coldstart_asleep", return_value=True), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=AssertionError("接続しない")):
            out = self.handler.list_messages(
                {"sessionID": ["ses_a"], "limit": ["100"], "tail": ["1"]})
            full = self.handler.list_messages(
                {"sessionID": ["ses_a"], "limit": ["3000"]})
        for payload in (out, full):
            self.assertTrue(payload["offline"])
            self.assertEqual([m["role"] for m in payload["messages"]],
                             ["user", "assistant"])

    def test_asleep_without_cache_skips_upstream(self):
        baton.SESSION_BACKEND["ses_none"] = "b"
        with mock.patch.object(baton, "coldstart_asleep", return_value=True), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=AssertionError("接続しない")):
            out = self.handler.list_messages(
                {"sessionID": ["ses_none"], "limit": ["100"], "tail": ["1"]})
        self.assertTrue(out["offline"])
        self.assertEqual(out["messages"], [])
        self.assertEqual(out["cachedAt"], 0)

    def test_wedged_noncold_backend_serves_cache(self):
        # 固まった（停止中でない）サーバーの500でチャットを壊さない。
        # 2026-12-17、/messages の500が14時以降41回の実測。
        self.assertFalse(baton.coldstart_is_target("main"))
        baton.SESSION_BACKEND["ses_a"] = "main"
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["100"]})
        self.assertTrue(out["offline"])
        self.assertEqual(out["messages"][1]["text"], "最新の返事")

    def test_unknown_backend_with_cache_serves_stale(self):
        # backend の対応が分からない場合も、キャッシュはそのセッションのものなので見せる
        # （offline と cachedAt で古さは UI に伝わる）。
        baton.SESSION_BACKEND.pop("ses_a", None)
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["100"]})
        self.assertTrue(out["offline"])
        self.assertTrue(out["messages"])

    def test_unknown_backend_without_cache_raises(self):
        baton.SESSION_BACKEND["ses_nocache"] = "main"
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            with self.assertRaises(baton.RelayError):
                self.handler.list_messages({"sessionID": ["ses_nocache"], "limit": ["100"]})

    def test_peek_uses_disk_cache(self):
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = baton.session_peek("ses_a")
        self.assertEqual(out["text"], "最新の返事")

    def test_peek_asleep_does_not_connect(self):
        baton.SESSION_BACKEND["ses_nocache"] = "b"
        with mock.patch.object(baton, "coldstart_asleep", return_value=True), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=AssertionError("接続しない")):
            out = baton.session_peek("ses_a")
            empty = baton.session_peek("ses_nocache")
        self.assertEqual(out["text"], "最新の返事")
        self.assertTrue(empty["unavailable"])

    def test_offline_does_not_touch_active_or_inbox(self):
        # 保存分を表示している間は上流へ行わない（会話取得の失敗のあとに
        # active/inbox が直列でタイムアウトを待つと tail が 32 秒になる）。
        calls = []

        def rec_active():
            calls.append("active")
            return set()

        def rec_inbox(*args, **kwargs):
            calls.append("inbox")
            raise baton.RelayError("down", 503)

        with mock.patch.object(baton, "active_session_ids", side_effect=rec_active), \
                mock.patch.object(baton, "session_inbox", side_effect=rec_inbox), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages(
                {"sessionID": ["ses_a"], "limit": ["50"], "tail": ["1"]})
        self.assertTrue(out["offline"])
        self.assertEqual(calls, [])  # 上流へは行かない
        self.assertIsNone(out["inbox"])

    def test_slow_tail_does_not_wait_for_active_or_inbox(self):
        # 会話の取得が遅い（上流停滞の兆候）ときは、active（最長10秒）・
        # inbox（最長15秒）を待たず直近の値で代替する（10-30 秒の tail 対策）。
        calls = []

        def rec_active():
            calls.append("active")
            return set()

        def rec_inbox(*args, **kwargs):
            calls.append("inbox")
            return {"inbox": []}

        with mock.patch.object(baton, "TAIL_SLOW_FETCH_SECONDS", 0.0), \
                mock.patch.object(baton, "active_session_ids", side_effect=rec_active), \
                mock.patch.object(baton, "session_inbox", side_effect=rec_inbox), \
                mock.patch.object(baton, "oc_request", return_value={"data": []}):
            out = self.handler.list_messages(
                {"sessionID": ["ses_a"], "limit": ["50"], "tail": ["1"]})
        self.assertEqual(calls, [])  # active/inbox は待たない
        self.assertFalse(out["running"])
        self.assertIsNone(out["inbox"])

    def test_fast_tail_still_checks_active(self):
        # 速い取得（健全なとき）は従来どおり active を正とする。
        with mock.patch.object(baton, "active_session_ids",
                               return_value=frozenset({"ses_a"})), \
                mock.patch.object(baton, "session_inbox",
                                  return_value={"inbox": []}), \
                mock.patch.object(baton, "oc_request", return_value={"data": []}):
            out = self.handler.list_messages(
                {"sessionID": ["ses_a"], "limit": ["50"], "tail": ["1"]})
        self.assertTrue(out["running"])

    def test_peek_short_budget_when_cached(self):
        # 保存済みプレビューがあるときは短い予算で切り上げ、保存分を返す
        # （プレビューが上流停止で 15 秒待って 503 になるのを防ぐ）。
        seen = []

        def slow(method, path, body=None, timeout=120.0):
            seen.append(timeout)
            raise baton.RelayError("上流が止まっている", 503)

        with mock.patch.object(baton, "oc_request", side_effect=slow):
            out = baton.session_peek("ses_a")
        self.assertEqual(out["text"], "最新の返事")
        self.assertEqual(seen, [baton.PEEK_CACHE_BUDGET])

    def test_peek_keeps_long_budget_without_cache(self):
        # 保存分が無いときも、peek は一覧の添え物なので短く待つ（v0.10.499 で 15→8）。
        # 停止中（503）は通信エラーを画面へ返さず、空のプレビュー（unavailable）にする。
        seen = []

        def slow(method, path, body=None, timeout=120.0):
            seen.append(timeout)
            raise baton.RelayError("上流が止まっている", 503)

        with mock.patch.object(baton, "oc_request", side_effect=slow):
            out = baton.session_peek("ses_nocache")
        self.assertTrue(out.get("unavailable"))
        self.assertEqual(out["text"], "")
        self.assertEqual(seen, [8])


if __name__ == "__main__":
    unittest.main()
