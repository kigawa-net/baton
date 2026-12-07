import datetime
import importlib.machinery
import importlib.util
import json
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

JST = datetime.timezone(datetime.timedelta(hours=9))


def at(hour, minute):
    return datetime.datetime(2026, 12, 2, hour, minute, tzinfo=JST)


class TickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sched_file = str(Path(self.tmp.name) / "schedules.json")
        self.orig_file = baton.SCHEDULES_FILE
        baton.SCHEDULES_FILE = Path(self.sched_file)
        self.orig_prompt = baton.execute_prompt
        self.orig_active = baton.active_sessions
        self.orig_inbox = baton.inbox_count
        baton.execute_prompt = lambda body, d: {}
        baton.active_sessions = lambda: set()
        baton.inbox_count = lambda sid: 0

    def tearDown(self):
        baton.SCHEDULES_FILE = self.orig_file
        baton.execute_prompt = self.orig_prompt
        baton.active_sessions = self.orig_active
        baton.inbox_count = self.orig_inbox
        self.tmp.cleanup()

    def save(self, items):
        Path(self.sched_file).write_text(json.dumps(items), encoding="utf-8")

    def load(self):
        return json.loads(Path(self.sched_file).read_text(encoding="utf-8"))

    def test_cron_fires_once(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "0 * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 1)
        self.assertEqual(self.load()[0]["lastRun"], "2026-12-02T15:00")
        # 同じ分は二重発火しない。
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 0)
        # 次の時は発火しない（毎時0分のみ）。
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 30)), 0)

    def test_disabled_skipped(self):
        self.save([{"id": "sch_1", "enabled": False, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 0)

    def test_skip_when_busy(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "sessionID": "ses_1", "onBusy": "skip",
                    "lastRun": None}])
        baton.active_sessions = lambda: {"ses_1"}
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 1)
        item = self.load()[0]
        self.assertTrue(item["lastStatus"]["skipped"])
        self.assertEqual(item["lastRun"], "2026-12-02T15:00")

    def test_runat_oneshot(self):
        self.save([{"id": "sch_1", "enabled": True, "runAt": "2026-12-02T15:00",
                    "text": "x", "newSession": True, "lastRun": None}])
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 5)), 1)
        item = self.load()[0]
        self.assertFalse(item["enabled"])
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 5)), 0)


if __name__ == "__main__":
    unittest.main()
