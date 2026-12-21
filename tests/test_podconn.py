"""2 pod で動かすための追加分のテスト（assets からの接続情報の読み出しと送信前の確定）。"""

import datetime
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}, "strikes": {}}
baton._limit_cache = {"at": 0.0, "limits": None}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()

JST = datetime.timezone(datetime.timedelta(hours=9))


def at(hour, minute):
    return datetime.datetime(2026, 12, 2, hour, minute, tzinfo=JST)


class ReadServiceFallbackTest(unittest.TestCase):
    """pod から動かすと main の service.json が無い。assets の config/service.json を使う。"""

    def test_reads_asset_when_file_missing(self):
        payload = json.dumps({"url": "http://oc:8080", "password": "pw"}).encode()
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "asset_get", return_value=payload) as get, \
                mock.patch.object(baton, "SERVICE_FILE",
                                  Path("/nonexistent/state/service.json")):
            url, user, password = baton.read_service()
        self.assertEqual(url, "http://oc:8080")
        self.assertEqual(password, "pw")
        self.assertEqual(user, "opencode")
        get.assert_called_once_with("config/service.json")

    def test_missing_everywhere_is_503(self):
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "asset_get", return_value=None), \
                mock.patch.object(baton, "SERVICE_FILE",
                                  Path("/nonexistent/state/service.json")):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.read_service()
        self.assertEqual(ctx.exception.status, 503)

    def test_file_mode_keeps_error(self):
        with mock.patch.object(baton, "db_enabled", return_value=False), \
                mock.patch.object(baton, "SERVICE_FILE",
                                  Path("/nonexistent/state/service.json")):
            with self.assertRaises(baton.RelayError):
                baton.read_service()


class BackendPasswordFallbackTest(unittest.TestCase):
    """pod の password_file は pod 内に無い。assets（state/pods/...）から読む。"""

    BACKEND = {
        "name": "docs",
        "url": "http://pod:8080",
        "password_file": "/home/kigawa/.local/state/opencode/pods/docs/opencode/pod.password",
    }

    def test_reads_asset_when_file_missing(self):
        payload = json.dumps({"password": "podpw"}).encode()
        # HOME は実行環境で違うので基準を固定する（CI でも同じ相対パスになるように）。
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "POD_PASSWORD_BASE",
                                  Path("/home/kigawa/.local/state/opencode/pods")), \
                mock.patch.object(baton, "asset_get", return_value=payload) as get:
            url, user, password = baton.backend_conn(self.BACKEND)
        self.assertEqual((url, password), ("http://pod:8080", "podpw"))
        get.assert_called_once_with("state/pods/docs/opencode/pod.password")

    def test_asset_miss_is_503(self):
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "asset_get", return_value=None):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.backend_conn(self.BACKEND)
        self.assertEqual(ctx.exception.status, 503)

    def test_outside_pod_base_is_not_looked_up(self):
        # POD_PASSWORD_BASE の外を指す password_file は assets に無いので探さない。
        # 読めない実在ファイルだと実行ユーザーの権限に依存するので、無いパスを使う。
        backend = dict(self.BACKEND, password_file="/etc/baton-no-such-password")
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "asset_get", return_value=None) as get:
            with self.assertRaises(baton.RelayError):
                baton.backend_conn(backend)
        get.assert_not_called()


class ImportIncludesOwnConfigTest(unittest.TestCase):
    def test_imports_baton_tree(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            config = home / ".config" / "baton"
            config.mkdir(parents=True)
            (config / "backends.json").write_text(
                json.dumps({"backends": []}), encoding="utf-8")
            with mock.patch.object(baton, "db_enabled", return_value=True), \
                    mock.patch.object(baton, "HOME", home), \
                    mock.patch.object(baton, "CONFIG_DIR", config), \
                    mock.patch.object(baton, "POD_PASSWORD_BASE",
                                      home / ".local" / "state" / "opencode" / "pods"), \
                    mock.patch.object(baton, "_safe_asset_local", return_value=None), \
                    mock.patch.object(baton, "asset_put_many", return_value=1) as put:
                baton.import_opencode_assets()
            paths = [call[0][0][i][0]
                     for call in put.call_args_list
                     for i in range(len(call[0][0]))]
            self.assertIn("baton/backends.json", paths)


class SchedulerClaimTest(unittest.TestCase):
    """送信より先に lastRun を確定する（送信中のリーダー交代で二重送信しない）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sched_file = Path(self.tmp.name) / "schedules.json"
        self.orig_file = baton.SCHEDULES_FILE
        baton.SCHEDULES_FILE = self.sched_file
        self.orig_prompt = baton.execute_prompt
        self.orig_active = baton.active_sessions
        self.orig_inbox = baton.inbox_count
        baton.active_sessions = lambda: set()
        baton.inbox_count = lambda sid: 0

    def tearDown(self):
        baton.SCHEDULES_FILE = self.orig_file
        baton.execute_prompt = self.orig_prompt
        baton.active_sessions = self.orig_active
        baton.inbox_count = self.orig_inbox
        self.tmp.cleanup()

    def save(self, items):
        self.sched_file.write_text(json.dumps(items), encoding="utf-8")

    def load(self):
        return json.loads(self.sched_file.read_text(encoding="utf-8"))

    def test_last_run_is_saved_before_execute(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])
        seen = {}

        def prompt(body, directory):
            seen["lastRun"] = self.load()[0].get("lastRun")
            return {}

        baton.execute_prompt = prompt
        baton.scheduler_tick("/tmp", at(15, 0))
        self.assertEqual(seen["lastRun"], "2026-12-02T15:00")

    def test_two_ticks_fire_once(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])
        sent = []

        def prompt(body, directory):
            sent.append(body)
            return {}

        baton.execute_prompt = prompt
        results = []
        barrier = threading.Barrier(2)

        def tick():
            barrier.wait()
            results.append(baton.scheduler_tick("/tmp", at(15, 0)))

        threads = [threading.Thread(target=tick) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(sent), 1)

    def test_failure_still_claims(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])

        def prompt(body, directory):
            raise RuntimeError("boom")

        baton.execute_prompt = prompt
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 1)
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 0)
        self.assertFalse(self.load()[0]["lastStatus"]["ok"])


if __name__ == "__main__":
    unittest.main()
