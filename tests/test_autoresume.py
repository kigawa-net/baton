"""pod の再起動などで中断した run を続きから自動で再開する仕組み。"""
import importlib.machinery
import importlib.util
import json
import stat
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_autoresume", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton.ASYNC_WATCH.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class AutoResumeTest(unittest.TestCase):
    SID = "ses_1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name
        self.config = Path(tmp.name) / "baton"
        self.file = self.config / "run-journal.json"
        patch = mock.patch.object(baton, "CONFIG_DIR", self.config)
        self.addCleanup(patch.stop)
        patch.start()
        self.active = set()
        active_patch = mock.patch.object(
            baton, "active_session_ids", side_effect=lambda: frozenset(self.active))
        self.addCleanup(active_patch.stop)
        active_patch.start()
        self.messages = []
        self.entries = {}  # sessionID -> newest message list
        self.oc_error = None
        self.orig_oc = baton.oc_request
        baton.oc_request = self.fake_oc
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.execute = mock.Mock(return_value={})
        execute_patch = mock.patch.object(baton, "execute_prompt", self.execute)
        self.addCleanup(execute_patch.stop)
        execute_patch.start()
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def fake_oc(self, method, path, body=None, timeout=120):
        if self.oc_error is not None:
            raise self.oc_error
        for sid, messages in self.entries.items():
            if path.startswith(f"/api/session/{sid}/message"):
                return {"data": [dict(m) for m in messages]}
        raise AssertionError(f"unexpected: {method} {path}")

    def register(self, payload=None, directory=None, message_id="msg_user"):
        baton.watch_run_resume(
            self.SID, payload if payload is not None else {"text": "hi"},
            self.directory if directory is None else directory,
            message_id=message_id)
        state = json.loads(self.file.read_text(encoding="utf-8"))
        return state["entries"][self.SID]

    def journal(self):
        if not self.file.exists():
            return {}
        return json.loads(self.file.read_text(encoding="utf-8"))["entries"]

    def assistant(self, finish="tool-calls", created=0, content=None, **extra):
        message = {"type": "assistant", "id": "msg_a", "finish": finish,
                   "content": content or [],
                   "time": {"created": created or int(time.time() * 1000)}}
        message.update(extra)
        return message

    def user(self, mid="msg_user", created=0, **extra):
        message = {"type": "user", "id": mid, "text": "hi",
                   "time": {"created": created or int(time.time() * 1000)}}
        message.update(extra)
        return message

    # --- 登録 ---

    def test_registers_run_private_journal(self):
        entry = self.register(message_id="msg_1")
        self.assertEqual(entry["sessionID"], self.SID)
        self.assertEqual(entry["directory"], self.directory)
        self.assertEqual(entry["messageID"], "msg_1")
        self.assertEqual(entry["attempts"], 0)
        self.assertFalse(entry["seenActive"])
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)

    def test_skips_sends_that_do_not_start_a_run(self):
        for payload in ({"text": "hi", "resume": False},
                        {"files": []},
                        {"delivery": "steer", "resume": False}):
            with self.subTest(payload=payload):
                baton.watch_run_resume(self.SID, payload, self.directory)
        self.assertEqual(self.journal(), {})
        # delivery 省略時の既定 queue も、エージェントを起動する送信なので見張る。
        baton.watch_run_resume(self.SID, {"text": "hi", "delivery": "queue"},
                               self.directory)
        self.assertIn(self.SID, self.journal())

    def test_journal_failure_does_not_break_sending(self):
        with mock.patch.object(baton, "_save_run_journal",
                               side_effect=OSError("disk full")):
            baton.watch_run_resume(self.SID, {"text": "hi"}, self.directory)
        self.assertFalse(self.file.exists())

    def test_attempts_are_inherited_from_auto_resume_metadata(self):
        entry = self.register({
            "text": baton.RUN_RESUME_TEXT,
            "metadata": {"autoResume": {"at": 1, "attempts": 1}},
        }, message_id="msg_resume")
        self.assertEqual(entry["attempts"], 1)

    def test_journal_is_bounded_and_tolerates_corrupt_file(self):
        self.config.mkdir(parents=True, exist_ok=True)
        self.file.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.journal_corrupt_load(), {})
        orig_max = baton.RUN_WATCH_MAX
        self.addCleanup(setattr, baton, "RUN_WATCH_MAX", orig_max)
        baton.RUN_WATCH_MAX = 2
        for index in range(4):
            baton.watch_run_resume(f"ses_{index}", {"text": "hi"}, self.directory)
        entries = self.journal()
        self.assertEqual(len(entries), 2)
        self.assertIn("ses_2", entries)
        self.assertIn("ses_3", entries)

    def journal_corrupt_load(self):
        with baton.RUN_JOURNAL_LOCK:
            return baton._load_run_journal()["entries"]

    # --- 状態の分類 ---

    def test_run_resume_state(self):
        now = 1_000_000
        cases = [
            ({"type": "idle", "outcome": "succeeded"}, now, "done"),
            ({"type": "idle", "outcome": "failed",
              "error": {"type": "aborted", "message": "interrupted"}}, now, "stopped"),
            ({"type": "idle", "outcome": "failed",
              "error": {"type": "provider.quota", "message": "No balance"}}, now, "error"),
            (self.assistant("stop", now), now, "done"),
            (self.assistant("tool-calls", now), now, "interrupted"),
            (self.assistant("", now), now, "interrupted"),
            (self.assistant("length", now), now, "done"),
            (self.assistant("error", now), now, "done"),
            (self.assistant("error", now,
                            error={"type": "aborted", "message": "Step interrupted"}),
             now, "stopped"),
            (self.assistant("error", now,
                            error={"type": "provider.quota", "message": "No balance"}),
             now, "error"),
            (self.assistant("stop", now, content=[
                {"type": "tool", "name": "question", "id": "call_1",
                 "state": {"status": "running"}, "executed": False}]), now, "waiting"),
            (self.assistant("stop", now, content=[
                {"type": "tool", "name": "question", "id": "call_1",
                 "state": {"status": "completed"}, "executed": True}]), now, "done"),
            (self.user("msg_user", now), now, "interrupted"),
            (self.user("msg_other", now), now, "takeover"),
            ({"type": "unknown"}, now, "unknown"),
        ]
        for message, sent_at, expected in cases:
            with self.subTest(message=message.get("type"), case=expected):
                self.assertEqual(
                    baton.run_resume_state(message, sent_at, "msg_user"), expected)
        # messageID が取れない版は時刻で後続の発言を見分ける。
        self.assertEqual(
            baton.run_resume_state(self.user("x", now + 5000), now, ""), "takeover")
        self.assertEqual(
            baton.run_resume_state(self.user("x", now + 10), now, ""), "interrupted")

    # --- 再開する・しない ---

    def test_sees_active_then_resumes_after_two_suspect_checks(self):
        entry = self.register()
        sent_at = entry["sentAt"]
        self.active.add(self.SID)
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 15_000), 0)
        self.assertTrue(self.journal()[self.SID]["seenActive"])
        self.assertEqual(self.execute.call_count, 0)

        # /active から消えたが、まだ未完了のアシスタント発言（tool-calls の途中）。
        self.active.clear()
        created = sent_at + 1000
        self.entries[self.SID] = [self.assistant("tool-calls", created)]
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 20_000), 0)
        self.assertEqual(self.journal()[self.SID]["suspect"], 1)
        self.assertEqual(self.execute.call_count, 0)

        def resend(body, directory):
            # 本物の prompt() と同じく、送信成功で見張りを登録し直す。
            baton.watch_run_resume(body["sessionID"], body, directory,
                                   message_id="msg_resume")
            return {}

        self.execute.side_effect = resend
        resumed_at = sent_at + 35_000
        self.assertEqual(baton.run_resume_tick(now_ms=resumed_at), 1)
        body, directory = self.execute.call_args.args
        self.assertEqual(directory, self.directory)
        self.assertEqual(body["sessionID"], self.SID)
        self.assertEqual(body["directory"], self.directory)
        self.assertEqual(body["text"], baton.RUN_RESUME_TEXT)
        self.assertEqual(body["metadata"]["autoResume"]["attempts"], 1)
        self.assertEqual(body["metadata"]["autoResume"]["at"], resumed_at)
        entry = self.journal()[self.SID]
        self.assertEqual(entry["attempts"], 1)
        self.assertEqual(entry["messageID"], "msg_resume")
        self.assertEqual(entry["suspect"], 0)

    def test_resumes_run_never_observed_active_after_grace(self):
        entry = self.register()
        sent_at = entry["sentAt"]
        self.entries[self.SID] = [self.user("msg_user", sent_at)]
        # 起動猶予（60秒）の間は /active に載っていなくても待つ。
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 30_000), 0)
        self.assertEqual(self.journal()[self.SID]["suspect"], 0)
        self.assertEqual(self.execute.call_count, 0)
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 61_000), 0)
        self.assertEqual(self.journal()[self.SID]["suspect"], 1)
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 76_000), 1)
        self.assertEqual(self.execute.call_count, 1)

    def test_ignores_stale_message_before_send(self):
        entry = self.register()
        sent_at = entry["sentAt"]
        self.entries[self.SID] = [self.assistant("stop", sent_at - 60_000)]
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 61_000), 0)
        self.assertEqual(self.execute.call_count, 0)
        self.assertIn(self.SID, self.journal())

    def test_does_not_resume_finished_stopped_failed_or_taken_over(self):
        cases = [
            ("done", self.assistant("stop", 0)),
            ("idle-done", {"type": "idle", "outcome": "succeeded"}),
            ("stopped", self.assistant("error", 0, error={
                "type": "aborted", "message": "Step interrupted"})),
            ("error", self.assistant("error", 0, error={
                "type": "provider.quota", "message": "No balance"})),
            ("waiting", self.assistant("stop", 0, content=[
                {"type": "tool", "name": "question", "id": "call_1",
                 "state": {"status": "running"}, "executed": False}])),
            ("takeover", self.user("msg_other", 0)),
        ]
        for name, newest in cases:
            with self.subTest(case=name):
                if self.file.exists():
                    self.file.unlink()
                entry = self.register()
                sent_at = entry["sentAt"]
                created = newest.get("time")
                if isinstance(created, dict) and not created.get("created"):
                    created["created"] = sent_at + 1000
                self.entries[self.SID] = [newest]
                # 1回目で分類が決まり、drop される（suspect にしない）。
                self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 61_000), 0)
                self.assertEqual(self.journal(), {})
                self.assertEqual(self.execute.call_count, 0)

    def test_drops_after_max_attempts(self):
        baton.watch_run_resume(self.SID, {
            "text": baton.RUN_RESUME_TEXT,
            "metadata": {"autoResume": {"at": 1, "attempts": baton.RUN_WATCH_MAX_ATTEMPTS}},
        }, self.directory, message_id="msg_user")
        sent_at = self.journal()[self.SID]["sentAt"]
        self.entries[self.SID] = [self.assistant("tool-calls", sent_at + 1000)]
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 61_000), 0)
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 76_000), 0)
        self.assertEqual(self.journal(), {})
        self.assertEqual(self.execute.call_count, 0)

    def test_expires_after_ttl(self):
        entry = self.register()
        sent_at = entry["sentAt"]
        self.assertEqual(
            baton.run_resume_tick(now_ms=sent_at + baton.RUN_WATCH_TTL_MS + 1), 0)
        self.assertEqual(self.journal(), {})
        self.assertEqual(self.execute.call_count, 0)

    def test_upstream_down_waits_without_counting_suspects(self):
        entry = self.register()
        sent_at = entry["sentAt"]
        self.oc_error = baton.RelayError("起動中", 503, {"waking": True})
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 61_000), 0)
        self.assertEqual(self.journal()[self.SID]["suspect"], 0)
        self.oc_error = None
        self.entries[self.SID] = [self.assistant("tool-calls", sent_at + 1000)]
        self.assertEqual(baton.run_resume_tick(now_ms=sent_at + 76_000), 0)
        self.assertEqual(self.journal()[self.SID]["suspect"], 1)

    def test_failed_resume_send_keeps_entry_for_retry(self):
        entry = self.register()
        sent_at = entry["sentAt"]
        self.entries[self.SID] = [self.assistant("tool-calls", sent_at + 1000)]
        self.execute.side_effect = baton.RelayError("起動中", 503)
        baton.run_resume_tick(now_ms=sent_at + 61_000)
        baton.run_resume_tick(now_ms=sent_at + 76_000)
        self.assertEqual(self.execute.call_count, 1)
        after = self.journal()[self.SID]
        # 送信に失敗したので sentAt は進めず、試行回数だけ数える。
        self.assertEqual(after["sentAt"], sent_at)
        self.assertEqual(after["attempts"], 1)
        self.assertEqual(after["suspect"], 0)
        self.execute.side_effect = None
        baton.run_resume_tick(now_ms=sent_at + 91_000)
        baton.run_resume_tick(now_ms=sent_at + 106_000)
        self.assertEqual(self.execute.call_count, 2)
        self.assertEqual(self.execute.call_args.args[0]["metadata"]["autoResume"]
                         ["attempts"], 2)

    # --- 配線・表示 ---

    def test_prompt_registers_run_resume_watch(self):
        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p2", "id": "b"}}}
            if path == "/api/session/ses_1/prompt":
                return {"data": {"id": "msg_sent"}}
            if path.startswith("/api/session/ses_1/message"):
                return {"data": []}
            if path == "/api/session/active":
                return {"data": {}}
            if path == "/api/model":
                return {"data": [{"providerID": "p2", "id": "b"}]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=self.directory)
        handler.prompt({"sessionID": "ses_1", "text": "hi"})
        entry = self.journal()["ses_1"]
        self.assertEqual(entry["messageID"], "msg_sent")
        self.assertEqual(entry["directory"], self.directory)

    def test_render_conversation_marks_auto_resume_sender(self):
        messages = baton._render_conversation([
            {"type": "user", "id": "m1", "text": baton.RUN_RESUME_TEXT,
             "metadata": {"autoResume": {"at": 123, "attempts": 2}},
             "time": {"created": 1000}},
            {"type": "user", "id": "m2", "text": "manual", "time": {"created": 2000}},
        ])
        self.assertEqual(messages[0]["autoResume"], {"at": 123, "attempts": 2})
        self.assertIsNone(messages[0]["autoResend"])
        self.assertIsNone(messages[1]["autoResume"])

    def test_ui_shows_auto_resume_note(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn("autoresume-note", source)
        self.assertIn("pod の再起動などで中断したため", source)


if __name__ == "__main__":
    unittest.main()
