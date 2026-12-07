import datetime
import importlib.machinery
import importlib.util
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- schedule helpers (shared, testable) ---"
END = "// --- /schedule helpers ---"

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


class ScheduleTest(unittest.TestCase):
    def test_cron_parse_ok(self):
        parsed = baton.cron_parse("0 8 * * *")
        self.assertEqual(len(parsed), 5)
        self.assertEqual(parsed[0], {0})
        self.assertEqual(parsed[1], {8})

    def test_cron_parse_variants(self):
        self.assertEqual(baton.cron_parse("*/15 * * * *")[0], set(range(0, 60, 15)))
        self.assertEqual(baton.cron_parse("0 7 * * 1-5")[4], {1, 2, 3, 4, 5})

    def test_cron_parse_bad(self):
        for bad in ["", "0 8 * *", "0 8 * * * *", "x * * * *", "61 * * * *", "*/0 * * * *"]:
            with self.assertRaises(baton.RelayError, msg=bad):
                baton.cron_parse(bad)

    def test_cron_matches(self):
        parsed = baton.cron_parse("0 8 * * *")
        monday = datetime.datetime(2026, 11, 30, 8, 0)  # Monday
        self.assertTrue(baton.cron_matches(parsed, monday))
        self.assertFalse(baton.cron_matches(parsed, monday.replace(minute=1)))
        weekday = baton.cron_parse("0 7 * * 1-5")
        self.assertTrue(baton.cron_matches(weekday, monday.replace(hour=7)))
        self.assertFalse(baton.cron_matches(weekday, monday.replace(hour=7, day=29)))  # Sunday

    def test_cron_next(self):
        start = datetime.datetime(2026, 11, 30, 7, 59)  # Monday
        nxt = baton.cron_next("0 8 * * *", start)
        self.assertEqual((nxt.hour, nxt.minute, nxt.day), (8, 0, 30))
        nxt2 = baton.cron_next("0 8 * * *", start.replace(hour=8, minute=0))
        self.assertEqual((nxt2.month, nxt2.day, nxt2.hour, nxt2.minute), (12, 1, 8, 0))  # 翌日

    def test_parse_runat(self):
        self.assertEqual(baton.parse_runat("2026-12-01T08:00"), "2026-12-01T08:00")
        self.assertEqual(baton.parse_runat("2026-12-01T08:00:45"), "2026-12-01T08:00")
        with self.assertRaises(baton.RelayError):
            baton.parse_runat("tomorrow")

    def test_describe_runat(self):
        item = {"id": "sch_x", "name": "n", "runAt": "2030-01-01T08:00", "enabled": True, "lastRun": None}
        self.assertEqual(baton.describe_schedule(item)["nextRun"], "2030-01-01T08:00")
        done = dict(item, lastRun="2030-01-01T08:00")
        self.assertIsNone(baton.describe_schedule(done)["nextRun"])

    def test_session_scheduled_marker(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        item = {"id": "sch_1", "name": "n", "runAt": "2030-01-01T08:00",
                "enabled": True, "lastRun": None, "sessionID": "ses_1"}
        plain = handler.simplify_session({"id": "ses_1", "title": "T"}, False)
        self.assertIsNone(plain.get("scheduled"))
        self.assertEqual(plain.get("scheduleCount", 0), 0)
        marked = handler.simplify_session({"id": "ses_1", "title": "T"}, False, [item])
        self.assertEqual(marked["scheduleCount"], 1)
        self.assertEqual(marked["scheduled"]["nextRun"], "2030-01-01T08:00")

    def test_session_busy_time(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        plain = handler.simplify_session({"id": "ses_1", "title": "T"}, False)
        self.assertIsNone(plain.get("busy"))
        busy = handler.simplify_session(
            {"id": "ses_1", "title": "T", "time": {"busy": 1796193541821, "idle": 1796193000000}},
            {"ses_1"})
        self.assertTrue(busy["active"])
        self.assertEqual(busy["busy"], 1796193541821)

    def test_on_busy(self):
        self.assertEqual(baton.resolve_delivery("queue", True), ("send", None))
        self.assertEqual(baton.resolve_delivery("queue", False), ("send", None))
        self.assertEqual(baton.resolve_delivery("steer", True), ("send", "steer"))
        self.assertEqual(baton.resolve_delivery("steer", False), ("send", None))
        self.assertEqual(baton.resolve_delivery("skip", True), ("skip", None))
        self.assertEqual(baton.resolve_delivery("skip", False), ("send", None))
        self.assertEqual(baton.resolve_delivery("bogus", True), ("send", None))
        self.assertEqual(
            baton.validate_schedule({"name": "a", "cron": "0 8 * * *", "text": "x", "onBusy": "skip"})["onBusy"],
            "skip",
        )
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "a", "cron": "0 8 * * *", "text": "x", "onBusy": "nope"})

    def test_validate_schedule(self):
        good = baton.validate_schedule({"name": "朝会", "cron": "0 8 * * *", "text": "hello"})
        self.assertEqual(good["cron"], "0 8 * * *")
        once = baton.validate_schedule({"name": "once", "runAt": "2026-12-01T08:00", "text": "x"})
        self.assertEqual(once["runAt"], "2026-12-01T08:00")
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "", "cron": "0 8 * * *", "text": "x"})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "a", "cron": "bad", "text": "x"})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "a", "cron": "0 8 * * *", "text": "  "})
        with self.assertRaises(baton.RelayError):
            # cron も runAt も無しは不可
            baton.validate_schedule({"name": "a", "text": "x"})
        with self.assertRaises(baton.RelayError):
            # 両方指定は不可
            baton.validate_schedule({"name": "a", "cron": "0 8 * * *", "runAt": "2026-12-01T08:00", "text": "x"})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"name": "a", "runAt": "not-a-date", "text": "x"})
        partial = baton.validate_schedule({"enabled": False}, partial=True)
        self.assertEqual(partial, {"enabled": False})
        with self.assertRaises(baton.RelayError):
            baton.validate_schedule({"sessionID": "ses_1", "newSession": True}, partial=True)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("node"), "node is required")
class ScheduleHelperTest(unittest.TestCase):
    def test_build_body(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("mode", schedModeOf({runAt: "2026-12-01T08:00"}), "once");
check("mode-repeat", schedModeOf({cron: "0 8 * * *"}), "repeat");
let b = buildSchedBody({name: "n", mode: "once", runAt: "2026-12-01T08:00", cron: "", text: "hi", enabled: true, target: "current", sessionID: "ses_abc"});
check("once", b, {name: "n", text: "hi", enabled: true, runAt: "2026-12-01T08:00", cron: "", sessionID: "ses_abc"});
b = buildSchedBody({name: "n", mode: "repeat", runAt: "", cron: "0 8 * * *", text: "hi", enabled: true, target: "new", directory: "/tmp", sessionID: ""});
check("new", b, {name: "n", text: "hi", enabled: true, cron: "0 8 * * *", runAt: "", newSession: true, directory: "/tmp", title: "n"});
check("target-found", schedTargetLabel({sessionID: "ses_1"}, [{id: "ses_1", title: "T", directory: "/d"}]), {kind: "session", id: "ses_1", text: "送信先: T（/d）", found: true});
check("target-missing", schedTargetLabel({sessionID: "ses_9"}, []), {kind: "session", id: "ses_9", text: "送信先: ses_9", found: false});
check("target-new", schedTargetLabel({directory: "/tmp"}, []), {kind: "new", id: null, text: "送信先: 新規セッション（/tmp）", found: false});
b = buildSchedBody({name: "n", mode: "repeat", runAt: "", cron: "0 * * * *", text: "x", enabled: true, onBusy: "skip", target: "current", sessionID: "ses_1", directory: ""});
check("onbusy", b.onBusy, "skip");
console.log("sched-helper OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sched-helper OK", result.stdout)
