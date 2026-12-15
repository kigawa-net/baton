"""停止中（コールドスリープ）でも会話を読めるようにするディスクキャッシュ。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_offline", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_offline", loader)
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
     "content": [{"type": "text", "text": "最新の返事"}]},
    {"id": "m1", "type": "user", "time": {"created": 1000},
     "text": "こんにちは", "payload": {"text": "こんにちは", "files": []}},
]


class OfflineBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.cfgdir = pathlib.Path(self.d.name) / "cfg"
        self.cfgdir.mkdir()
        self.backends = self.cfgdir / "backends.json"
        self.backends.write_text(json.dumps(CFG), encoding="utf-8")
        self.db = self.cfgdir / "cache.db"
        patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.backends),
            mock.patch.object(baton, "CONFIG_DIR", self.cfgdir),
            mock.patch.object(baton, "CACHE_DB_FILE", self.db),
            mock.patch.object(baton, "load_config", return_value={}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton._MSG_DISK["seen"].clear()
        baton._MSG_DISK["pruned"] = 0.0
        baton._COLDSTART_CONF.update(at=0.0, value=None)
        baton.SESSION_BACKEND.clear()
        baton.SESSION_BACKEND["ses_a"] = "b"
        baton._INDEX.update(key=None, loaded=False, map={})
        baton._CACHE.update(key=None, sessions={}, projects={})
        baton._close_cache_db()


class DiskCacheTest(OfflineBase):
    def test_roundtrip(self):
        baton.message_cache_disk_put("ses_a", MESSAGES)
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual([m["id"] for m in got["messages"]], ["m2", "m1"])
        self.assertTrue(got["at"] > 0)
        self.assertTrue(self.db.is_file())

    def test_missing_is_none(self):
        self.assertIsNone(baton.message_cache_disk_get("ses_zzz"))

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

    def test_throttled_writes(self):
        baton.message_cache_disk_put("ses_a", MESSAGES)
        updated = [dict(MESSAGES[0], content=[{"type": "text", "text": "追記"}])] + MESSAGES[1:]
        baton.message_cache_disk_put("ses_a", updated)   # 60秒以内なので書かない
        got = baton.message_cache_disk_get("ses_a")
        self.assertEqual(got["messages"][0]["content"][0]["text"], "最新の返事")


class MigrationTest(OfflineBase):
    def test_legacy_json_is_migrated(self):
        (self.cfgdir / "session-cache.json").write_text(json.dumps({
            "sessions": {"b": [{"id": "ses_a", "title": "旧", "time": {"updated": 3}}]},
            "projects": {"b": [{"id": "prj_1", "name": "P"}]},
        }), encoding="utf-8")
        (self.cfgdir / "session-backends.json").write_text(
            json.dumps({"ses_a": "b"}), encoding="utf-8")
        messages = self.cfgdir / "messages"
        messages.mkdir()
        (messages / "ses_a.json").write_text(json.dumps(
            {"sessionID": "ses_a", "at": 123, "messages": MESSAGES}), encoding="utf-8")
        baton._close_cache_db()
        baton._INDEX.update(key=None, loaded=False, map={})
        self.assertEqual(baton.session_backend_load(), {"ses_a": "b"})
        got = baton.session_cache_sessions("b")
        self.assertEqual([item["title"] for item in got], ["旧"])
        self.assertEqual([p["id"] for p in baton.session_cache_projects("b")], ["prj_1"])
        entry = baton.message_cache_disk_get("ses_a")
        self.assertEqual([m["id"] for m in entry["messages"]], ["m2", "m1"])
        self.assertFalse((self.cfgdir / "session-cache.json").exists())
        self.assertFalse(messages.exists())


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

    def test_waking_error_is_not_hidden(self):
        error = baton.RelayError("起動中", 503, {"waking": True})
        with mock.patch.object(baton, "oc_request", side_effect=error):
            with self.assertRaises(baton.RelayError) as caught:
                self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["100"]})
        self.assertTrue(caught.exception.extra.get("waking"))

    def test_cold_backend_without_cache_is_empty_but_offline(self):
        baton.SESSION_BACKEND["ses_none"] = "b"
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = self.handler.list_messages({"sessionID": ["ses_none"], "limit": ["100"]})
        self.assertTrue(out["offline"])
        self.assertEqual(out["messages"], [])
        self.assertEqual(out["cachedAt"], 0)

    def test_unknown_backend_is_not_hidden(self):
        baton.SESSION_BACKEND.pop("ses_a", None)
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            with self.assertRaises(baton.RelayError):
                self.handler.list_messages({"sessionID": ["ses_a"], "limit": ["100"]})

    def test_peek_uses_disk_cache(self):
        with mock.patch.object(baton, "oc_request",
                               side_effect=baton.RelayError("接続できません", 503)):
            out = baton.session_peek("ses_a")
        self.assertEqual(out["text"], "最新の返事")


if __name__ == "__main__":
    unittest.main()
