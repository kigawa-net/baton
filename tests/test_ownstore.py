import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
loader_mod = None
import importlib.machinery
import importlib.util

loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}, "strikes": {}}
baton._limit_cache = {"at": 0.0, "limits": None}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()


class FakeConn:
    """GET_LOCK / IS_USED_LOCK だけ答える偽の MariaDB 接続。"""

    def __init__(self, results):
        self.results = results
        self.queries = []

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query, params=None):
                conn.queries.append(query)
                for key, value in conn.results.items():
                    if key in query:
                        self.row = value
                        return
                self.row = None

            def fetchone(self):
                row = getattr(self, "row", None)
                return (row,) if row is not None else None

        return Cur()


class FakeAssets:
    def __init__(self):
        self.store = {}

    def put(self, path, data, mode=0):
        self.store[str(path)] = bytes(data)

    def get(self, path):
        return self.store.get(str(path))

    def delete(self, path):
        return self.store.pop(str(path), None) is not None


class OwnStoreTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.assets = FakeAssets()
        # 実ファイルの設定先は一切触らない。すべて tmp へ向け直す。
        self._path_originals = {}
        for name in ("BACKENDS_FILE", "CONFIG_FILE", "CONFIG_DIR", "SCHEDULES_FILE",
                     "SHORTCUTS_FILE", "MODELS_FILE", "ORDER_FILE", "HISTORY_FILE",
                     "USAGE_FILE", "ROUTING_FILE", "STATE_DIR", "LEGACY_CONFIG_FILE",
                     "LEGACY_SHORTCUTS_FILE"):
            self._path_originals[name] = getattr(baton, name)
            setattr(baton, name, self.dir / (name.lower() + ".json"))
        self.db_enabled = False
        self._originals = {}
        patches = {
            "db_enabled": lambda: self.db_enabled,
            "asset_get": self.assets.get,
            "asset_put": self.assets.put,
            "asset_delete": self.assets.delete,
            "_db_get_lock": lambda name, timeout: True,
            "_db_release_lock": lambda name: None,
        }
        for name, value in patches.items():
            self._originals[name] = getattr(baton, name)
            setattr(baton, name, value)
        baton._LEADER.update(db=False, since=0.0)
        baton._BACKENDS_DB_CACHE.update(at=0.0, value=None)

    def tearDown(self):
        for name, value in self._path_originals.items():
            setattr(baton, name, value)
        for name, value in self._originals.items():
            setattr(baton, name, value)
        baton._LEADER.update(db=False, since=0.0)
        self.tmp.cleanup()

    def enable_db(self):
        self.db_enabled = True


class OwnStoreFileModeTest(OwnStoreTestBase):
    def test_read_missing_returns_default(self):
        path = self.dir / "x.json"
        self.assertEqual(baton.own_read("schedules", path, list), [])
        self.assertEqual(baton.own_read("config", path, dict), {})

    def test_write_then_read_roundtrip(self):
        path = self.dir / "sub" / "x.json"
        baton.own_write("schedules", path, [{"name": "朝会"}])
        self.assertEqual(baton.own_read("schedules", path, list), [{"name": "朝会"}])
        # JSON は整形して書く（人が読める形を維持）。
        self.assertIn("\n", path.read_text(encoding="utf-8"))

    def test_store_roundtrip_schedules_and_config(self):
        baton.save_schedules([{"name": "s1"}])
        self.assertEqual(baton.load_schedules(), [{"name": "s1"}])
        baton.save_config_file({"host": "127.0.0.1"})
        self.assertEqual(baton.load_config(), {"host": "127.0.0.1"})

    def test_store_lock_is_reentrant_without_db(self):
        with baton.StoreLock("history"):
            with baton.StoreLock("history"):
                pass


class OwnStoreDbModeTest(OwnStoreTestBase):
    def setUp(self):
        super().setUp()
        self.enable_db()

    def test_db_settings_has_deadline(self):
        # MariaDB が死にかけのとき読み書きが無期限にブロックすると
        # _DB["lock"] を掴んだまま全ハンドラが止まる（2026-12-19 00:41-00:48 に
        # 7分間の完全凍結を実測）。読み書きに締切を置いて最短で解放する。
        with mock.patch.dict(os.environ, {"BATON_DB_HOST": "192.0.2.10"}):
            settings = baton.db_settings()
        self.assertEqual(settings["connect_timeout"], 5)
        self.assertEqual(settings["read_timeout"], 30)
        self.assertEqual(settings["write_timeout"], 30)

    def test_read_prefers_db_and_imports_file_once(self):
        path = self.dir / "schedules.json"
        path.write_text(json.dumps([{"name": "from-file"}]), encoding="utf-8")
        self.assets.put(baton.own_asset_path("schedules"),
                        json.dumps([{"name": "from-db"}]).encode("utf-8"))
        self.assertEqual(baton.own_read("schedules", path, list), [{"name": "from-db"}])
        # DB が空のときはファイルを正として取り込む。
        self.assets.store.pop(baton.own_asset_path("schedules"), None)
        self.assertEqual(baton.own_read("schedules", path, list), [{"name": "from-file"}])
        self.assertIn(baton.own_asset_path("schedules"), self.assets.store)

    def test_write_goes_to_db_and_file_only_when_parent_exists(self):
        in_pod = self.dir / "pod" / "baton.json"  # 親ディレクトリが無い（pod の想定）
        baton.own_write("config", in_pod, {"a": 1})
        self.assertEqual(self.assets.get(baton.own_asset_path("config")),
                         b'{"a": 1}')
        self.assertFalse(in_pod.exists())
        on_host = self.dir / "cfg" / "baton.json"
        on_host.parent.mkdir(parents=True)
        baton.own_write("config", on_host, {"a": 2})
        self.assertEqual(json.loads(on_host.read_text(encoding="utf-8")), {"a": 2})

    def test_hot_config_reads_are_cached_and_writes_invalidate(self):
        # 送信経路で models/config/policy を何十回も読むため、DB モードでは
        # 短い TTL で覚える。返り値を書き換えてもキャッシュを壊さない。
        self.assets.put(baton.own_asset_path("config"),
                        json.dumps({"routing": {"x": 1}}).encode("utf-8"))
        calls = []
        orig_get = self.assets.get

        def counting_get(path):
            calls.append(path)
            return orig_get(path)

        with mock.patch.object(baton, "asset_get", side_effect=counting_get):
            first = baton.load_config()
            self.assertEqual(first["routing"], {"x": 1})
            first["routing"]["x"] = 99
            self.assertEqual(baton.load_config()["routing"], {"x": 1})
            self.assertEqual(len(calls), 1)
            baton.own_write("config", baton.CONFIG_FILE,
                            {"routing": {"x": 2}})
            self.assertEqual(baton.load_config()["routing"], {"x": 2})
            self.assertEqual(len(calls), 2)

    def test_hot_config_cache_is_db_mode_only(self):
        # ファイルモードは即時反映（テストや単体運用でファイルを直接書く）。
        self.db_enabled = False
        baton.CONFIG_FILE.write_text(json.dumps({"routing": {"x": 1}}),
                                     encoding="utf-8")
        self.assertEqual(baton.load_config()["routing"], {"x": 1})
        baton.CONFIG_FILE.write_text(json.dumps({"routing": {"x": 2}}),
                                     encoding="utf-8")
        self.assertEqual(baton.load_config()["routing"], {"x": 2})

    def test_nested_store_lock_is_reentrant(self):
        # own_write は StoreLock の内側。呼び出し側がさらに握ってもデッドロックしない。
        with baton.StoreLock("config"):
            baton.own_write("config", self.dir / "a.json", {"x": 1})

    def test_load_schedules_reads_db(self):
        self.assets.put(baton.own_asset_path("schedules"),
                        json.dumps([{"name": "a"}, "not-dict"]).encode("utf-8"))
        self.assertEqual(baton.load_schedules(), [{"name": "a"}])

    def test_backends_write_and_read(self):
        payload = {"default": "main",
                   "backends": [{"name": "main", "url": "http://x:1"}]}
        self.assertIsNone(baton.read_backends_raw())
        baton.write_backends_file(payload)
        self.assertEqual(baton.read_backends_raw()["default"], "main")
        self.assertEqual(baton.load_backends()["order"], ["main"])
        # 空にすると DB 側の1件も消える（単一接続に戻す）。
        baton.write_backends_file({"backends": []})
        self.assertNotIn(baton.own_asset_path("backends"), self.assets.store)
        self.assertIsNone(baton.read_backends_raw())

    def test_become_leader_follows_named_lock(self):
        conn = FakeConn({"GET_LOCK": 1})
        with mock.patch.object(baton, "_db_leader_conn", return_value=conn):
            self.assertTrue(baton.become_leader())
            self.assertTrue(baton.is_leader())
        # ロックが自分のものでない（=他の pod がリーダー）ときは担当しない。
        conn2 = FakeConn({"GET_LOCK": 0, "IS_USED_LOCK": False})
        baton._LEADER.update(db=False, since=0.0)
        with mock.patch.object(baton, "_db_leader_conn", return_value=conn2):
            self.assertFalse(baton.become_leader())
            self.assertFalse(baton.is_leader())

    def test_leader_without_db_is_self(self):
        self.db_enabled = False
        self.assertTrue(baton.become_leader())
        self.assertTrue(baton.is_leader())


class LeaderWiringTest(unittest.TestCase):
    SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

    def test_background_loops_are_leader_gated(self):
        # 二重送信・二重停止を防ぐため、裏方のうち「他 pod と重複するとまずい」
        # ものはリーダーだけが走らせる。
        for fn in ("scheduler_loop", "send_queue_loop", "coldstart_loop",
                   "credential_sync_loop", "coder_sweep_loop"):
            idx = self.SOURCE.index("def " + fn + "(")
            block = self.SOURCE[idx:idx + 900]
            self.assertIn("become_leader()", block, fn)

    def test_own_files_cover_the_shared_state(self):
        for key in ("config", "backends", "schedules", "shortcuts", "models",
                    "order", "history", "usage", "routing"):
            self.assertIn('"%s"' % key, self.SOURCE)


if __name__ == "__main__":
    unittest.main()


class ExportStateTest(OwnStoreTestBase):
    def test_export_writes_present_entries_only(self):
        self.enable_db()
        self.assets.put(baton.own_asset_path("config"),
                        json.dumps({"host": "0.0.0.0"}).encode("utf-8"))
        self.assets.put(baton.own_asset_path("schedules"),
                        json.dumps([{"name": "s"}]).encode("utf-8"))
        target, written = baton.export_state(str(self.dir / "out"))
        out = Path(target)
        self.assertEqual(written, ["baton.json", "schedules.json"])
        self.assertEqual(json.loads((out / "baton.json").read_text(encoding="utf-8")),
                         {"host": "0.0.0.0"})
        self.assertEqual(json.loads((out / "schedules.json").read_text(encoding="utf-8")),
                         [{"name": "s"}])
        # DB に無い項目のファイルは作らない（古い内容で上書きしない）。
        self.assertFalse((out / "backends.json").exists())

    def test_export_requires_db_mode(self):
        with self.assertRaises(baton.RelayError):
            baton.export_state(str(self.dir / "out"))


class TmpNameTest(unittest.TestCase):
    def test_tmp_name_is_unique_per_write(self):
        # 固定名の .tmp は並行書き込みで潰し合って os.replace が
        # FileNotFoundError になる（2026-12-21 12:05 POST /ui-state 500 の実測）。
        self.assertIn("secrets.token_hex(4)}.tmp", SOURCE)
        self.assertNotIn('path.with_suffix(".tmp")', SOURCE)


class TmpNameTest(unittest.TestCase):
    def test_tmp_name_is_unique_per_write(self):
        # 固定名の .tmp は並行書き込みで潰し合って os.replace が
        # FileNotFoundError になる（2026-12-21 12:05 POST /ui-state 500 の実測）。
        self.assertIn("secrets.token_hex(4)}.tmp", SOURCE)
        self.assertNotIn('path.with_suffix(".tmp")', SOURCE)
