import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_tailgate", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_tailgate", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw"},
    ],
}

MESSAGES = [
    {"id": "m2", "type": "assistant", "time": {"created": 2000},
     "content": [{"type": "text", "text": "前の返事"}]},
    {"id": "m1", "type": "user", "time": {"created": 1000},
     "text": "前の質問", "payload": {"text": "前の質問", "files": []}},
]


class TailGateBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        cfgdir = pathlib.Path(self.d.name) / "cfg"
        cfgdir.mkdir()
        backends = cfgdir / "backends.json"
        backends.write_text(json.dumps(CFG), encoding="utf-8")
        patches = [
            mock.patch.object(baton, "BACKENDS_FILE", backends),
            mock.patch.object(baton, "CONFIG_DIR", cfgdir),
            mock.patch.object(baton, "CACHE_DB_FILE", cfgdir / "cache.db"),
            mock.patch.object(baton, "load_config", return_value={}),
            mock.patch.object(baton, "cache_dsn", return_value=None),
            mock.patch.object(baton, "active_session_ids", return_value=set()),
            mock.patch.object(baton, "session_inbox",
                              side_effect=baton.RelayError("down", 503)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton._MSG_DISK["seen"].clear()
        baton._MSG_DISK["pending"].clear()
        baton._MSG_DISK["pruned"] = 0.0
        baton._close_cache_db()
        with baton._MESSAGES_TAIL_LOCK:
            baton._MESSAGES_TAIL_INFLIGHT.clear()
        self.addCleanup(baton._close_cache_db)
        self.addCleanup(self.clear_inflight)
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=str(self.d.name))

    def clear_inflight(self):
        with baton._MESSAGES_TAIL_LOCK:
            baton._MESSAGES_TAIL_INFLIGHT.clear()


class TailGateTest(TailGateBase):
    def test_gate_is_single_flight(self):
        with baton.messages_tail_gate("ses_1") as first:
            self.assertTrue(first)
            with baton.messages_tail_gate("ses_1") as second:
                self.assertFalse(second)  # 取り直しは 1 つ
        with baton.messages_tail_gate("ses_1") as third:
            self.assertTrue(third)  # 抜けると空く

    def test_other_session_is_not_blocked(self):
        with baton.messages_tail_gate("ses_1"):
            with baton.messages_tail_gate("ses_2") as other:
                self.assertTrue(other)  # 違う会話は待たない

    def test_second_poll_serves_cache_without_upstream(self):
        # 取り直し中の 2 件目は保存済みで返す（上流へ行かない＝詰まらない）。
        baton.message_cache_disk_put("ses_1", MESSAGES)
        baton.SESSION_BACKEND["ses_1"] = "b"
        with baton.messages_tail_gate("ses_1"):
            def fail(method, path, body=None, timeout=120.0):
                raise AssertionError("取り直し中の 2 件目は上流へ行かない")

            with mock.patch.object(baton, "oc_request", side_effect=fail):
                out = self.handler.list_messages(
                    {"sessionID": ["ses_1"], "limit": ["50"], "tail": ["1"]})
        self.assertNotIn("offline", out)  # 障害ではなく「取り直し中の保存済み」
        self.assertEqual([m["id"] for m in out["messages"]], ["m1", "m2"])

    def test_leader_fetches_and_clears_gate(self):
        def fake(method, path, body=None, timeout=120.0):
            return {"data": list(MESSAGES)}  # desc で返る想定

        with mock.patch.object(baton, "oc_request", side_effect=fake):
            out = self.handler.list_messages(
                {"sessionID": ["ses_1"], "limit": ["50"], "tail": ["1"]})
        self.assertEqual([m["id"] for m in out["messages"]], ["m1", "m2"])
        with baton._MESSAGES_TAIL_LOCK:
            self.assertNotIn("ses_1", baton._MESSAGES_TAIL_INFLIGHT)


class PodUpCacheTest(unittest.TestCase):
    def setUp(self):
        baton._POD_UP_CACHE.clear()
        self.addCleanup(baton._POD_UP_CACHE.clear)

    def test_uses_cached_result_within_ttl(self):
        calls = []

        def fake_up(name, timeout=3.0):
            calls.append(name)
            return False

        with mock.patch.object(baton, "coldstart_pod_up", side_effect=fake_up):
            self.assertFalse(baton.coldstart_pod_up_cached("b"))
            self.assertFalse(baton.coldstart_pod_up_cached("b"))
        self.assertEqual(len(calls), 1)  # 2 回目は確認しない

    def test_expired_entry_probes_again(self):
        with mock.patch.object(baton, "coldstart_pod_up", return_value=False):
            baton.coldstart_pod_up_cached("b")
        at, up, window = baton._POD_UP_CACHE["b"]
        baton._POD_UP_CACHE["b"] = (at - baton.POD_UP_CACHE_TTL - 1.0, up, window)
        calls = []

        def fake_up(name, timeout=3.0):
            calls.append(name)
            return False

        with mock.patch.object(baton, "coldstart_pod_up", side_effect=fake_up):
            self.assertFalse(baton.coldstart_pod_up_cached("b"))
        self.assertEqual(len(calls), 1)

    def test_new_wake_window_invalidates_cache(self):
        # 新しい起動の窓では前の窓の結果を使い回さない（起動試行ごとに確認する）。
        with mock.patch.object(baton, "coldstart_pod_up", return_value=False):
            self.assertFalse(baton.coldstart_pod_up_cached("b"))
        with baton.COLDSTART["lock"]:
            baton.COLDSTART["wakeWindow"]["b"] = time.time()
        calls = []

        def fake_up(name, timeout=3.0):
            calls.append(name)
            return True

        with mock.patch.object(baton, "coldstart_pod_up", side_effect=fake_up):
            self.assertTrue(baton.coldstart_pod_up_cached("b"))
        self.assertEqual(len(calls), 1)

    def test_true_is_cached_too(self):
        with mock.patch.object(baton, "coldstart_pod_up", return_value=True):
            self.assertTrue(baton.coldstart_pod_up_cached("b"))
            self.assertTrue(baton.coldstart_pod_up_cached("b"))


if __name__ == "__main__":
    unittest.main()
