"""定期送信を複数インスタンスで動かしても二重に送らないことのテスト。"""

import datetime
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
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


class ClaimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sched_file = Path(self.tmp.name) / "schedules.json"
        self.orig_file = baton.SCHEDULES_FILE
        baton.SCHEDULES_FILE = self.sched_file
        self.orig_prompt = baton.execute_prompt
        self.orig_active = baton.active_sessions
        self.orig_inbox = baton.inbox_count
        self.sent = []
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

    def test_two_instances_fire_once(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])

        def prompt(body, directory):
            self.sent.append(body)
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
        self.assertEqual(len(self.sent), 1)

    def test_edit_during_send_is_kept(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])

        def prompt(body, directory):
            # 送信中に GUI が別の予約を追加した状況。
            items = self.load()
            items.append({"id": "sch_2", "enabled": True, "cron": "0 0 * * *",
                          "text": "y", "newSession": True, "lastRun": None})
            self.save(items)
            return {}

        baton.execute_prompt = prompt
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 1)
        items = {item["id"]: item for item in self.load()}
        self.assertIn("sch_2", items)
        self.assertEqual(items["sch_1"]["lastRun"], "2026-12-02T15:00")
        self.assertTrue(items["sch_1"]["lastStatus"]["ok"])

    def test_failure_still_claims(self):
        self.save([{"id": "sch_1", "enabled": True, "cron": "* * * * *",
                    "text": "x", "newSession": True, "lastRun": None}])

        def prompt(body, directory):
            raise RuntimeError("boom")

        baton.execute_prompt = prompt
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 1)
        self.assertEqual(baton.scheduler_tick("/tmp", at(15, 0)), 0)
        item = self.load()[0]
        self.assertFalse(item["lastStatus"]["ok"])
        self.assertEqual(item["lastRun"], "2026-12-02T15:00")


if __name__ == "__main__":
    unittest.main()
