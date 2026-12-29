"""コールドスタート: 停止中の pod backend をアイドルで 0 にし、アクセスで起こす。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import fake_cache  # noqa: E402
loader = importlib.machinery.SourceFileLoader("baton_cold", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_cold", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw",
         "directories": ["/dev/proj-b"]},
        {"name": "c", "url": "http://c:1", "password": "pw"},
    ],
}


class ColdBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.backends = pathlib.Path(self.d.name) / "backends.json"
        self.backends.write_text(json.dumps(CFG), encoding="utf-8")
        self.real_cache_dsn = baton.cache_dsn  # 本体の条件を試すため差し替え前に取る
        self.store = fake_cache.FakeCacheStore(baton)
        self.patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.backends),
            mock.patch.object(baton, "load_config", return_value={}),
            mock.patch.object(baton, "cache_dsn", return_value=None),
            # 保存先は dict の擬似物（本物の MariaDB へは繋がない）。
            mock.patch.object(baton, "mariadb", return_value=self.store),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.SESSION_BACKEND.clear()
        baton.COLDSTART["replicas"].clear()
        baton.COLDSTART["last"].clear()
        baton.COLDSTART["inflight"].clear()
        baton.COLDSTART["waking"].clear()
        baton.COLDSTART["wakeWindow"].clear()
        with baton.COLDSTART["lock"]:
            baton._WAKE_ASYNC.clear()
        baton.TERMINALS_OPEN["count"].clear()
        baton._COLDSTART_CONF.update(at=0.0, value=None)
        baton.wake_context(False)
        baton._INDEX.update(key=None, loaded=False, map={})
        baton._MARIADB_STORE.update(at=0.0, store=None, enabled=None)
        baton._MARIADB_CONF.update(at=0.0, dsn=None)
        baton._MSG_DISK["seen"].clear()
        baton._MSG_DISK["pending"].clear()
        baton._MSG_DISK["pruned"] = 0.0
        baton._cache_store_reset()


class ConfigTest(ColdBase):
    def test_targets_skip_entries_without_url(self):
        self.assertEqual(baton.coldstart_targets(),
                         {"b": "opencode-backend-b", "c": "opencode-backend-c"})

    def test_disabled_and_exclude(self):
        with mock.patch.object(baton, "load_config",
                               return_value={"coldStart": {"enabled": False}}):
            baton._COLDSTART_CONF.update(at=0.0, value=None)
            self.assertEqual(baton.coldstart_targets(), {})
        with mock.patch.object(baton, "load_config",
                               return_value={"coldStart": {"exclude": ["c"]}}):
            baton._COLDSTART_CONF.update(at=0.0, value=None)
            self.assertEqual(set(baton.coldstart_targets()), {"b"})

    def test_idle_minutes_and_env(self):
        with mock.patch.object(baton, "load_config",
                               return_value={"coldStart": {"idleMinutes": 45}}):
            baton._COLDSTART_CONF.update(at=0.0, value=None)
            self.assertEqual(baton.coldstart_config()["idleMinutes"], 45)
        with mock.patch.dict("os.environ", {"BATON_COLDSTART": "0"}):
            baton._COLDSTART_CONF.update(at=0.0, value=None)
            self.assertFalse(baton.coldstart_config()["enabled"])

    def test_invalid_idle_minutes_falls_back(self):
        with mock.patch.object(baton, "load_config",
                               return_value={"coldStart": {"idleMinutes": "x"}}):
            baton._COLDSTART_CONF.update(at=0.0, value=None)
            self.assertEqual(baton.coldstart_config()["idleMinutes"], 30)


class WakeTest(ColdBase):
    def test_wake_noop_when_already_up(self):
        with mock.patch.object(baton, "coldstart_pod_up", return_value=True), \
                mock.patch.object(baton, "_coldstart_scale_up") as scale:
            self.assertFalse(baton.coldstart_wake("b"))
        scale.assert_not_called()

    def test_wake_scales_and_waits(self):
        with mock.patch.object(baton, "coldstart_pod_up",
                               side_effect=[False, True]), \
                mock.patch.object(baton, "_coldstart_scale_up", return_value=True) as scale, \
                mock.patch.object(baton, "_wait_for", return_value=True) as wait:
            self.assertTrue(baton.coldstart_wake("b"))
        scale.assert_called_once_with("b")
        wait.assert_called_once()

    def test_wake_timeout_raises_waking(self):
        with mock.patch.object(baton, "coldstart_pod_up", return_value=False), \
                mock.patch.object(baton, "_coldstart_scale_up"), \
                mock.patch.object(baton, "_wait_for", return_value=False):
            with self.assertRaises(baton.RelayError) as caught:
                baton.coldstart_wake("b")
        self.assertEqual(caught.exception.status, 503)
        self.assertTrue(caught.exception.extra.get("waking"))

    def test_wake_ignores_non_target(self):
        with mock.patch.object(baton, "coldstart_pod_up") as up:
            self.assertFalse(baton.coldstart_wake("main"))
        up.assert_not_called()


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class AsyncWakeTest(ColdBase):
    """pod の起動を裏側（スレッド）で進める経路。リクエストは待たない。"""

    def test_async_kicks_thread_and_marks(self):
        with mock.patch.object(baton, "coldstart_pod_up", return_value=False) as up, \
                mock.patch.object(baton, "_coldstart_scale_up", return_value=True) as scale, \
                mock.patch.object(baton, "_wait_for", return_value=True):
            self.assertTrue(baton.coldstart_wake_async("b"))
            self.assertTrue(wait_until(lambda: "b" not in baton._WAKE_ASYNC))
        scale.assert_called_once_with("b")
        self.assertGreaterEqual(up.call_count, 1)
        # 上がったことが確認できているので窓と waking は消えている
        self.assertFalse(baton.coldstart_wake_window("b"))
        self.assertFalse(baton.coldstart_waking("b"))

    def test_async_is_single_flight(self):
        release = threading.Event()
        started = threading.Event()

        def slow_scale_up(name):
            started.set()
            release.wait(5)
            return True

        with mock.patch.object(baton, "coldstart_pod_up", return_value=False), \
                mock.patch.object(baton, "_coldstart_scale_up", side_effect=slow_scale_up), \
                mock.patch.object(baton, "_wait_for", return_value=True):
            self.assertTrue(baton.coldstart_wake_async("b"))
            self.assertTrue(started.wait(5))
            # 裏側で起動中のときは、もう一度呼んでもスレッドを増やさない
            self.assertTrue(baton.coldstart_wake_async("b"))
            release.set()
            self.assertTrue(wait_until(lambda: "b" not in baton._WAKE_ASYNC))
            # 終わったあとの呼び直しは新しい起動として扱う
            with mock.patch.object(baton, "coldstart_pod_up", return_value=True):
                self.assertFalse(baton.coldstart_wake_async("b"))

    def test_async_ignores_non_target(self):
        with mock.patch.object(baton, "coldstart_pod_up") as up:
            self.assertFalse(baton.coldstart_wake_async("main"))
        up.assert_not_called()

    def test_async_skips_when_already_up(self):
        with mock.patch.object(baton, "coldstart_pod_up", return_value=True), \
                mock.patch.object(baton, "_coldstart_scale_up") as scale:
            self.assertFalse(baton.coldstart_wake_async("b"))
        scale.assert_not_called()
        self.assertEqual(baton._WAKE_ASYNC, set())

    def test_async_failure_keeps_window_until_expiry(self):
        # 裏側の起動が失敗しても、窓の間は waking を即返し続ける（接続固まり防止）。
        # 窓は時間で切れるので、その後は本当のエラーが見える。
        with mock.patch.object(baton, "coldstart_pod_up", return_value=False), \
                mock.patch.object(baton, "_coldstart_scale_up",
                                  side_effect=baton.RelayError("kubectl 失敗", 503)):
            self.assertTrue(baton.coldstart_wake_async("b"))
            self.assertTrue(wait_until(lambda: "b" not in baton._WAKE_ASYNC))
        self.assertTrue(baton.coldstart_wake_window("b"))
        self.assertFalse(baton.coldstart_waking("b"))

    def test_scale_up_reads_replicas(self):
        deploy = {"spec": {"replicas": 0}}
        with mock.patch.object(baton, "kubectl_get", return_value=deploy), \
                mock.patch.object(baton, "kubectl_scale") as scale, \
                mock.patch.object(baton, "pods_invalidate"):
            self.assertTrue(baton._coldstart_scale_up("b"))
        scale.assert_called_once_with("opencode-backend-b", 1)

    def test_scale_up_does_not_scale_running(self):
        deploy = {"spec": {"replicas": 1}}
        with mock.patch.object(baton, "kubectl_get", return_value=deploy), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertFalse(baton._coldstart_scale_up("b"))
        scale.assert_not_called()

    def test_scale_up_without_kubectl_is_not_fatal(self):
        with mock.patch.object(baton, "kubectl_get",
                               side_effect=baton.RelayError("no kubectl", 503)):
            self.assertIsNone(baton._coldstart_scale_up("b"))


class RequestTest(ColdBase):
    def test_wake_is_async_and_raises_waking(self):
        # 起動は裏側（スレッド）に任せ、リクエストは waking を即返す。
        # 接続の再試行はしない（UI の自動再試行と送信待ちが担う）。
        kicks = []

        def fake(conn, method, path, body=None, timeout=1):
            raise baton.RelayError("down", 503)

        with mock.patch.object(baton, "_oc_request_to", side_effect=fake), \
                mock.patch.object(baton, "coldstart_wake_async",
                                  side_effect=kicks.append) as wake_async:
            with self.assertRaises(baton.RelayError) as caught:
                baton.coldstart_request("b", ("http://b:1", "u", "p"),
                                        "GET", "/api/session/ses_x")
        self.assertTrue(caught.exception.extra.get("waking"))
        self.assertEqual(kicks, ["b"])
        wake_async.assert_called_once_with("b")

    def test_no_wake_for_reads_when_not_user(self):
        with mock.patch.object(baton, "_oc_request_to",
                               side_effect=baton.RelayError("down", 503)), \
                mock.patch.object(baton, "coldstart_wake_async") as wake_async:
            with self.assertRaises(baton.RelayError):
                baton.coldstart_request("b", ("http://b:1", "u", "p"),
                                        "GET", "/api/session", wake=False)
        wake_async.assert_not_called()

    def test_oc_request_wakes_async_on_session_write(self):
        cfg = baton.load_backends()
        self.assertIsNotNone(cfg)
        calls = []

        def fake(conn, method, path, body=None, timeout=1):
            raise baton.RelayError("down", 503)

        with mock.patch.object(baton, "_oc_request_to", side_effect=fake), \
                mock.patch.object(baton, "backend_for_session", return_value="b"), \
                mock.patch.object(baton, "coldstart_wake_async") as wake_async:
            with self.assertRaises(baton.RelayError) as caught:
                baton.oc_request("POST", "/api/session/ses_x/prompt", {})
        self.assertTrue(caught.exception.extra.get("waking"))
        wake_async.assert_called_once_with("b")

    def test_oc_request_does_not_wake_for_list(self):
        with mock.patch.object(baton, "_oc_request_to",
                               side_effect=baton.RelayError("down", 503)), \
                mock.patch.object(baton, "coldstart_wake") as wake:
            # 止まっているだけなら空。UI は前の一覧を保ち、勝手に起こさない。
            self.assertEqual(baton.oc_request("GET", "/api/session")["data"], [])
        wake.assert_not_called()

    def test_wake_for_post_paths(self):
        self.assertTrue(baton._wake_for_post("/prompt"))
        self.assertTrue(baton._wake_for_post("/sessions"))
        self.assertTrue(baton._wake_for_post("/sessions/ses_x/interrupt"))
        self.assertFalse(baton._wake_for_post("/usage"))
        self.assertFalse(baton._wake_for_post("/history"))
        self.assertFalse(baton._wake_for_post("/restart"))
        self.assertFalse(baton._wake_for_post("/pods/b/start"))

    def test_success_clears_asleep_memory(self):
        # 停止中と覚えていた backend に応答できた（別 pod が起こした等）ときは
        # 休止の記憶を直し、以後も保存分だけを返し続けない。
        baton.coldstart_note("b", 0)
        self.assertTrue(baton.coldstart_asleep("b"))
        with mock.patch.object(baton, "_oc_request_to", return_value={"data": {}}):
            baton.coldstart_request("b", ("http://b:1", "u", "p"),
                                    "GET", "/api/session/ses_x/message", wake=False)
        self.assertFalse(baton.coldstart_asleep("b"))


class CachePrefetchTest(ColdBase):
    def setUp(self):
        super().setUp()
        baton._CACHE_PREFETCH["seen"].clear()
        baton._CACHE_PREFETCH["tried"].clear()
        self.addCleanup(baton._CACHE_PREFETCH["seen"].clear)
        self.addCleanup(baton._CACHE_PREFETCH["tried"].clear)

    def test_prefetches_recent_messages_for_running_pod(self):
        calls = []

        def fake(conn, method, path, body=None, timeout=1):
            calls.append(path)
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_x", "time": {"updated": 1000}}]}
            return {"data": [{"id": "m1", "type": "assistant",
                              "time": {"created": 1},
                              "content": [{"type": "text", "text": "hi"}]}]}

        with mock.patch.object(baton, "coldstart_targets",
                               return_value={"b": "opencode-backend-b"}), \
                mock.patch.object(baton, "coldstart_asleep", return_value=False), \
                mock.patch.object(baton, "coldstart_waking", return_value=False), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertEqual(baton.coldstart_cache_tick(), 1)
            self.assertEqual(baton.coldstart_cache_tick(), 0)  # 同じ更新なら取り直さない
        self.assertIsNotNone(self.store.messages_get("ses_x"))
        self.assertEqual(sum(1 for path in calls if "/message?" in path), 1)

    def test_skips_sleeping_pod(self):
        with mock.patch.object(baton, "coldstart_targets",
                               return_value={"b": "opencode-backend-b"}), \
                mock.patch.object(baton, "coldstart_asleep", return_value=True), \
                mock.patch.object(baton, "_oc_request_to") as req:
            self.assertEqual(baton.coldstart_cache_tick(), 0)
        req.assert_not_called()


class IdleTest(ColdBase):
    DEPLOY = {"metadata": {"name": "opencode-backend-b"},
              "spec": {"replicas": 1}, "status": {"readyReplicas": 1}}

    def test_not_ready_pod_is_never_stopped(self):
        """起動途中（Ready でない）の pod は、アイドル扱いで止めない。"""
        starting = {"metadata": {"name": "opencode-backend-b"},
                    "spec": {"replicas": 1}, "status": {}}
        baton.COLDSTART["last"]["b"] = 100
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [starting]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=False), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=100 + 31 * 60), [])
        scale.assert_not_called()

    def test_first_sight_starts_the_clock(self):
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=1000), [])
        scale.assert_not_called()
        self.assertEqual(baton.COLDSTART["last"]["b"], 1000)

    def test_stops_when_idle_and_not_busy(self):
        baton.COLDSTART["last"]["b"] = 100
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=False), \
                mock.patch.object(baton, "kubectl_scale") as scale, \
                mock.patch.object(baton, "pods_invalidate"):
            self.assertEqual(baton.coldstart_idle_tick(now=100 + 31 * 60), ["b"])
        scale.assert_called_once_with("opencode-backend-b", 0)

    def test_keeps_running_session(self):
        baton.COLDSTART["last"]["b"] = 100
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=True), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=100 + 60 * 60), [])
        scale.assert_not_called()

    def test_keeps_pending_question(self):
        baton.COLDSTART["last"]["b"] = 100
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=True), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=100 + 60 * 60), [])
        scale.assert_not_called()

    def test_keeps_recent_and_inflight(self):
        baton.COLDSTART["last"]["b"] = 1000
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=False), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=1010), [])
        scale.assert_not_called()
        baton.COLDSTART["inflight"]["b"] = 1
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=False), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=100 + 60 * 60), [])
        scale.assert_not_called()

    def test_skips_already_stopped(self):
        deploy = {"metadata": {"name": "opencode-backend-b"},
                  "spec": {"replicas": 0}}
        baton.COLDSTART["last"]["b"] = 0
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [deploy]})), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=60 * 60 * 24), [])
        scale.assert_not_called()
        self.assertTrue(baton.coldstart_asleep("b"))

    def test_keeps_terminal_sessions(self):
        # ターミナルを開いている間は、シェルごと消えるので止めない。
        baton.COLDSTART["last"]["b"] = 100
        baton.terminal_session_note("b", 1)
        self.addCleanup(baton.terminal_session_note, "b", -1)
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "coldstart_busy", return_value=False), \
                mock.patch.object(baton, "coldstart_pending_question", return_value=False), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            self.assertEqual(baton.coldstart_idle_tick(now=100 + 60 * 60), [])
        scale.assert_not_called()


class BusyGuardTest(ColdBase):
    """実行中か分からないときは止めない（止め損ねる方が安い）。"""

    DEPLOY = {"metadata": {"name": "opencode-backend-b"},
              "spec": {"replicas": 1}}

    def _tick(self, fake, now):
        baton.COLDSTART["last"]["b"] = 100
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": [self.DEPLOY]})), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake), \
                mock.patch.object(baton, "kubectl_scale") as scale:
            stopped = baton.coldstart_idle_tick(now=now)
        scale.assert_not_called()
        return stopped

    def test_busy_check_failure_does_not_stop(self):
        def fake(conn, method, path, body=None, timeout=1):
            raise baton.RelayError("timeout", 504)
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertTrue(baton.coldstart_busy("b"))
        self.assertEqual(self._tick(fake, 100 + 60 * 60), [])

    def test_unexpected_active_shape_does_not_stop(self):
        def fake(conn, method, path, body=None, timeout=1):
            return {"data": ["not-a-dict"]}
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertTrue(baton.coldstart_busy("b"))
        self.assertEqual(self._tick(fake, 100 + 60 * 60), [])

    def test_pending_question_check_failure_keeps_alive(self):
        def fake(conn, method, path, body=None, timeout=1):
            raise baton.RelayError("down", 503)
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertTrue(baton.coldstart_pending_question("b"))
        self.assertEqual(self._tick(fake, 100 + 60 * 60), [])

    def test_terminal_note_counts(self):
        self.assertEqual(baton.terminal_sessions_open("x"), 0)
        baton.terminal_session_note("x", 1)
        baton.terminal_session_note("x", 1)
        self.assertEqual(baton.terminal_sessions_open("x"), 2)
        baton.terminal_session_note("x", -2)
        self.assertEqual(baton.terminal_sessions_open("x"), 0)
        baton.terminal_session_note("x", -1)  # マイナスにはしない
        self.assertEqual(baton.terminal_sessions_open("x"), 0)
        self.assertEqual(baton.terminal_sessions_open(""), 0)  # main は常に 0


class StuckRunTest(ColdBase):
    """/active に固まった run が残っていても、すべて長時間無進捗なら止められる。

    固まった run（完了も中断も書かれない）が /active に残り続けると pod を
    止められず「数時間実行したまま」になる。進捗が古い実行だけなら固まった
    run 扱いにする。分からないものが混ざったら従来どおり止めない。
    """

    def _fake(self, active, sessions):
        def fake(conn, method, path, body=None, timeout=1):
            if path == "/api/session/active":
                return {"data": active}
            for sid, times in sessions.items():
                if path == "/api/session/" + sid:
                    return {"data": {"id": sid, "time": times}}
            raise baton.RelayError("not found", 404)
        return fake

    def test_all_stuck_allows_stop(self):
        now_ms = int(time.time() * 1000)
        old = now_ms - (baton.COLDSTART_STUCK_SECONDS + 600) * 1000
        fake = self._fake({"ses_a": {"type": "running"}},
                          {"ses_a": {"busy": old, "updated": old}})
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertFalse(baton.coldstart_busy("b"))

    def test_fresh_run_keeps_alive(self):
        now_ms = int(time.time() * 1000)
        fresh = now_ms - 60_000
        fake = self._fake({"ses_a": {"type": "running"}},
                          {"ses_a": {"busy": fresh, "updated": fresh}})
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertTrue(baton.coldstart_busy("b"))

    def test_unknown_session_keeps_alive(self):
        fake = self._fake({"ses_a": {"type": "running"}}, {})
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertTrue(baton.coldstart_busy("b"))

    def test_mixed_keeps_alive(self):
        now_ms = int(time.time() * 1000)
        old = now_ms - (baton.COLDSTART_STUCK_SECONDS + 600) * 1000
        fake = self._fake(
            {"ses_a": {"type": "running"}, "ses_b": {"type": "running"}},
            {"ses_a": {"busy": old, "updated": old},
             "ses_b": {"busy": now_ms - 60_000, "updated": now_ms - 60_000}})
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertTrue(baton.coldstart_busy("b"))

    def test_idle_written_stuck_allows_stop(self):
        # 完了記録のあるセッションでも /active に残り続けることがあり、
        # 進捗が古ければ固まった run として扱う。
        now_ms = int(time.time() * 1000)
        old = now_ms - (baton.COLDSTART_STUCK_SECONDS + 600) * 1000
        fake = self._fake({"ses_a": {"type": "running"}},
                          {"ses_a": {"busy": old, "idle": old + 1000, "updated": old}})
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            self.assertFalse(baton.coldstart_busy("b"))


class PendingQuestionTest(ColdBase):
    QUESTION = {"type": "tool", "name": "question", "id": "q1",
                "state": {"status": "running",
                          "input": {"questions": [{"header": "h", "question": "?"}]}}}

    def _run(self, messages):
        def fake(conn, method, path, body=None, timeout=1):
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_a"}]}
            return {"data": messages}
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            return baton.coldstart_pending_question("b")

    def test_unanswered_question_blocks_stop(self):
        self.assertTrue(self._run([{"type": "assistant", "content": [self.QUESTION]}]))

    def test_answered_question_does_not_block(self):
        self.assertFalse(self._run([{"type": "user", "content": []},
                                    {"type": "assistant", "content": [self.QUESTION]}]))

    def test_no_messages_does_not_block(self):
        self.assertFalse(self._run([]))


class SessionCacheTest(ColdBase):
    def test_cached_sessions_are_listed_offline(self):
        items = [{"id": "ses_a", "title": "A", "location": {"directory": "/dev/proj-b"},
                  "time": {"updated": 20}},
                 {"id": "ses_b", "title": "B",
                  "location": {"directory": "/dev/other"}, "time": {"updated": 10}}]
        baton.session_cache_put_sessions("b", items)

        def fake(conn, method, path, body=None, timeout=1):
            raise baton.RelayError("down", 503)

        baton.SESSION_BACKEND.clear()
        with mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            # 対象外（url なし）の main と、止まっている b/c だけ。
            data = baton.oc_request("GET", "/api/session?limit=50&order=desc")
        listed = {item["id"]: item for item in data["data"]}
        self.assertIn("ses_a", listed)
        self.assertIn("ses_b", listed)
        self.assertTrue(listed["ses_a"]["offline"])
        self.assertEqual(listed["ses_a"]["backend"], "b")
        self.assertEqual(baton.SESSION_BACKEND["ses_a"], "b")

    def test_cached_sessions_filter_by_directory(self):
        baton.session_cache_put_sessions("b", [
            {"id": "ses_a", "title": "A", "location": {"directory": "/dev/proj-b"},
             "time": {"updated": 20}},
            {"id": "ses_b", "title": "B", "location": {"directory": "/dev/other"},
             "time": {"updated": 10}}])
        got = baton.session_cache_sessions("b", {"directory": "/dev/proj-b"})
        self.assertEqual([item["id"] for item in got], ["ses_a"])
        got = baton.session_cache_sessions("b", {"search": "ses_b"})
        self.assertEqual([item["id"] for item in got], ["ses_b"])
        got = baton.session_cache_sessions("b", {"limit": "1"})
        self.assertEqual([item["id"] for item in got], ["ses_a"])

    def test_projects_cached(self):
        baton.session_cache_put_projects("b", [{"id": "prj_1", "name": "P"}])
        self.assertEqual(baton.session_cache_projects("b"), [{"id": "prj_1", "name": "P"}])

    def test_archive_flag_updates_cached_sessions(self):
        # 一覧の取得は既定 archived=false のため、アーカイブの変更は取得結果に
        # 現れない。停止中の pod はキャッシュで一覧を出すので、変更のたびに
        # 旗を揃えないと古い判定のまま出てしまう。
        baton.session_cache_put_sessions("b", [
            {"id": "ses_a", "title": "A", "location": {"directory": "/dev/proj-b"},
             "time": {"updated": 20}}])
        baton.session_backend_note("ses_a", "b")
        baton.session_cache_note_archived("ses_a", True)
        self.assertEqual(
            [i["id"] for i in baton.session_cache_sessions("b", {"archived": "false"})], [])
        self.assertEqual(
            [i["id"] for i in baton.session_cache_sessions("b", {"archived": "true"})], ["ses_a"])
        baton.session_cache_note_archived("ses_a", False)
        self.assertEqual(
            [i["id"] for i in baton.session_cache_sessions("b", {"archived": "false"})], ["ses_a"])

    def test_archive_flag_persists_in_store(self):
        baton._INDEX.update(key=None, loaded=False, map={})
        baton.session_backend_note("ses_x", "c")
        baton.session_cache_put_sessions(
            "c", [{"id": "ses_x", "title": "T", "time": {"updated": 5}}])
        baton.session_cache_note_archived("ses_x", True)
        self.assertEqual(
            [i["id"] for i in baton.session_cache_sessions("c", {"archived": "false"})], [])
        baton.session_cache_note_archived("ses_x", False)
        self.assertEqual(
            [i["id"] for i in baton.session_cache_sessions("c", {"archived": "false"})], ["ses_x"])

    def test_cache_dsn_not_searched_outside_config_dir(self):
        # 既定以外の backends.json では接続先を探さない（kubectl も叩かない）。
        # 保存先が無くても、索引はメモリ（_INDEX）に残る。
        baton.session_cache_put_sessions("b", [{"id": "ses_a", "time": {"updated": 1}}])
        baton.session_backend_note("ses_a", "b")
        self.assertFalse(baton._cache_db_enabled())
        baton._MARIADB_CONF.update(at=0.0, dsn=None)
        self.assertIsNone(self.real_cache_dsn())
        self.assertEqual(baton.session_backend_load(), {"ses_a": "b"})

    def test_index_and_sessions_persist_in_store(self):
        baton._INDEX.update(key=None, loaded=False, map={})
        baton.session_backend_note("ses_x", "c")
        baton.session_cache_put_sessions(
            "c", [{"id": "ses_x", "title": "T", "time": {"updated": 5}}])
        self.assertIn("ses_x", self.store.index)
        baton._INDEX.update(key=None, loaded=False, map={})
        self.assertEqual(baton.session_backend_load(), {"ses_x": "c"})
        items = baton.session_cache_sessions("c")
        self.assertEqual([item["id"] for item in items], ["ses_x"])
        self.assertEqual(items[0]["title"], "T")


class HealthTest(ColdBase):
    def test_sleeping_default_counts_as_ok(self):
        baton.coldstart_note("main", 0)
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("down", 503)) as req:
            health = baton.opencode_health()
        self.assertTrue(health["ok"])
        self.assertTrue(health["sleeping"])
        req.assert_not_called()  # endpoint の無い Service への接続待ち（2秒）を避ける

    def test_waking_default_skips_probe(self):
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["waking"]["main"] = time.time()
        with mock.patch.object(baton, "oc_request") as req:
            health = baton.opencode_health()
        self.assertTrue(health["ok"])
        self.assertTrue(health["sleeping"])
        req.assert_not_called()

    def test_real_failure_is_not_ok(self):
        baton.coldstart_note("main", 1)
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("down", 503)):
            health = baton.opencode_health()
        self.assertFalse(health["ok"])

    def test_health_cached_only_skips_db_backend_load(self):
        # DB 障害中でも /health が DB を待たない（readiness を落とさない）。
        cached = {"default": "main",
                  "backends": {"main": {"url": "http://oc:1", "password": "p"}},
                  "order": ["main"]}
        baton.coldstart_note("main", 1)
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "_BACKENDS_DB_CACHE",
                                  {"at": 0.0, "value": cached}), \
                mock.patch.object(baton, "load_backends",
                                  side_effect=AssertionError("DB を読んだ")), \
                mock.patch.object(baton, "oc_request",
                                  return_value={"version": "9.9"}) as req:
            health = baton.opencode_health(cached_only=True)
        self.assertTrue(health["ok"])
        self.assertEqual(health["version"], "9.9")
        self.assertEqual(req.call_args.kwargs.get("cfg"), cached)

    def test_health_cached_only_without_cache_does_not_read_db(self):
        baton.coldstart_note("main", 1)
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "_BACKENDS_DB_CACHE",
                                  {"at": 0.0, "value": None}), \
                mock.patch.object(baton, "load_backends",
                                  side_effect=AssertionError("DB を読んだ")), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=baton.RelayError("down", 503)) as req:
            health = baton.opencode_health(cached_only=True)
        self.assertFalse(health["ok"])
        self.assertEqual(health["error"], "down")
        self.assertIsNone(req.call_args.kwargs.get("cfg"))

    def test_health_cached_only_propagates_to_coldstart_without_db(self):
        # oc_request -> coldstart_request -> coldstart_is_target まで cached_only を
        # 伝えないと、途中で load_backends/load_config が DB を読み /health が 20 秒
        # 待たされる（2026-12-30 02:23 実測）。
        cfg = {"default": "main", "backends": {"main": {}}, "order": ["main"]}
        conf = {"enabled": True, "idleMinutes": 30, "exclude": []}
        baton.coldstart_note("main", 1)
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "_BACKENDS_DB_CACHE",
                                  {"at": 0.0, "value": cfg, "retry_at": 0.0}), \
                mock.patch.object(baton, "_COLDSTART_CONF",
                                  {"at": time.time(), "value": conf}), \
                mock.patch.object(baton, "load_backends",
                                  side_effect=AssertionError("load_backends を呼んだ")), \
                mock.patch.object(baton, "load_config",
                                  side_effect=AssertionError("load_config を呼んだ")), \
                mock.patch.object(baton, "read_service",
                                  return_value=("http://oc:1", "opencode", "pw")), \
                mock.patch.object(baton, "_oc_request_to",
                                  return_value={"version": "9.9"}) as req:
            health = baton.opencode_health(cached_only=True)
        self.assertTrue(health["ok"])
        self.assertEqual(health["version"], "9.9")
        self.assertEqual(req.call_args[0][1], "GET")

    def test_health_route_uses_cached_only(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn('"opencode": opencode_health(cached_only=True)', source)

    def test_unreachable_pod_backend_is_sleeping(self):
        # pod backend（コールドスタート対象）は止まっている・上がりかけの間も
        # 休止として正常扱い（アクセスで起動する。起動状態を出さない）。
        baton.coldstart_note("main", 1)  # 止めた覚えが無くても
        with mock.patch.object(baton, "coldstart_targets",
                               return_value={"main": "opencode-backend-main"}), \
                mock.patch.object(baton, "oc_request",
                                  side_effect=baton.RelayError(
                                      "OpenCode に接続できません（…）: timed out", 503)):
            health = baton.opencode_health()
        self.assertTrue(health["ok"])
        self.assertTrue(health["sleeping"])


class OfflineSessionTest(ColdBase):
    def test_simplify_session_marks_offline(self):
        handler = object.__new__(baton.Handler)
        out = handler.simplify_session(
            {"id": "ses_x", "offline": True, "time": {}}, False)
        self.assertTrue(out["offline"])
        out = handler.simplify_session({"id": "ses_y", "time": {}}, False)
        self.assertFalse(out["offline"])


class ObserveReplicasTest(ColdBase):
    """replicas の観測 (全 pod) と、停止中 backend を繋がない wire-up。"""

    DEPLOY_B = {"metadata": {"name": "opencode-backend-b"}, "spec": {"replicas": 0}}
    DEPLOY_C = {"metadata": {"name": "opencode-backend-c"}, "spec": {"replicas": 1}}

    def test_notes_replicas_for_k8s_backends(self):
        with mock.patch.object(baton, "kubectl_run", return_value=json.dumps(
                {"items": [self.DEPLOY_B, self.DEPLOY_C]})):
            out = baton.coldstart_observe_replicas()
        self.assertEqual(set(out), {"opencode-backend-b", "opencode-backend-c"})
        self.assertEqual(baton.COLDSTART["replicas"], {"b": 0, "c": 1})
        self.assertTrue(baton.coldstart_asleep("b"))
        self.assertFalse(baton.coldstart_asleep("c"))

    def test_missing_deployment_is_unknown(self):
        with mock.patch.object(baton, "kubectl_run",
                               return_value=json.dumps({"items": []})):
            baton.coldstart_observe_replicas()
        self.assertEqual(baton.COLDSTART["replicas"], {"b": None, "c": None})

    def test_kubectl_failure_keeps_previous(self):
        baton.coldstart_note("b", 0)
        with mock.patch.object(baton, "kubectl_run",
                               side_effect=baton.RelayError("だめ", 502)):
            self.assertIsNone(baton.coldstart_observe_replicas())
        self.assertEqual(baton.COLDSTART["replicas"].get("b"), 0)

    def test_fanout_skips_asleep_backend(self):
        baton.coldstart_note("b", 0)
        cfg = baton.load_backends()
        with mock.patch.object(baton, "_oc_request_to",
                               return_value={"data": []}) as req:
            results = baton._fanout_get(
                cfg, [("b", "/api/session/active"), ("c", "/api/session/active")], 3)
        req.assert_called_once()  # 停止中の b には繋がらない
        self.assertIn("停止中", str(results["b"][1]))
        self.assertIsNone(results["c"][1])

    def test_warm_backends_skips_asleep(self):
        baton.coldstart_note("b", 0)
        baton._BACKEND_UP.clear()
        with mock.patch.object(baton, "backend_conn",
                               side_effect=lambda b: ("conn", b["name"])), \
                mock.patch.object(baton, "_oc_request_to", return_value={}) as req:
            baton.warm_backends()
        probed = [c.args[0][1] for c in req.call_args_list
                  if c.args[1] == "GET" and c.args[2] == "/api/credential"]
        self.assertNotIn("b", probed)  # 停止中の b には繋がない
        self.assertIn("c", probed)
        self.assertIs(baton._BACKEND_UP.get("b"), False)


if __name__ == "__main__":
    unittest.main()
