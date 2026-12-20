"""連携イベント（GET /integrations/events）を検証する。

- イベントの記録と再開（since / reset / 取りこぼし）
- 接続中のセッションだけを巡回し、会話の変化をイベントにすること
- 巡回が停止中の pod を起こさないこと
- SSE が reset・id・event・data を返し、停止中で切れること
"""
import http.client
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "baton_integration_events", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_integration_events", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False

try:
    from test_send_integrity import FakeOC  # noqa: F401 - discover 経由の import
except ImportError:  # 単体実行（python3 -m unittest tests.xxx）のとき
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_send_integrity import FakeOC  # noqa: F401

SID = "ses_evt"
CHANNEL = "111111111111111111"


def assistant(text, mid):
    return {"type": "assistant", "id": mid, "finish": "stop",
            "content": [{"type": "text", "text": text}],
            "time": {"created": int(time.time() * 1000)}}


def failed(mid):
    return {"type": "idle", "id": mid, "outcome": "failed",
            "error": {"message": "上流が壊れた"},
            "time": {"created": int(time.time() * 1000)}}


def question(mid, executed=False):
    state = {"status": "completed" if executed else "running",
             "input": {"questions": [{"header": "確認",
                                      "question": "どれにしますか？",
                                      "options": [{"label": "A", "description": ""},
                                                  {"label": "B", "description": ""}]}]}}
    if executed:
        state["output"] = json.dumps([{"header": "確認",
                                       "question": "どれにしますか？",
                                       "answer": "A"}])
    part = {"type": "tool", "name": "question", "id": "call_1",
            "state": state, "executed": executed}
    return {"type": "assistant", "id": mid, "finish": "stop", "content": [part],
            "time": {"created": int(time.time() * 1000)}}


class EventTestBase(unittest.TestCase):
    def setUp(self):
        os.environ.pop("BATON_DB_HOST", None)
        self.tmp = tempfile.TemporaryDirectory(prefix="baton-events-")
        self.addCleanup(self.tmp.cleanup)
        self.original_file = baton.DISCORD_BINDING_FILE
        baton.DISCORD_BINDING_FILE = Path(self.tmp.name) / "bindings.json"
        self.addCleanup(setattr, baton, "DISCORD_BINDING_FILE", self.original_file)
        self.original_oc = baton.oc_request
        self.addCleanup(setattr, baton, "oc_request", self.original_oc)
        self.addCleanup(baton.wake_context, False)
        self.addCleanup(baton.integration_events_clear)
        self.addCleanup(baton._INTEGRATION_SNAPSHOT.clear)
        self.addCleanup(baton._INTEGRATION_ERROR.clear)
        baton.integration_events_clear()
        baton._INTEGRATION_SNAPSHOT.clear()
        baton._INTEGRATION_ERROR.clear()

    def bind(self, session_id=SID, channel=CHANNEL):
        return baton.discord_binding_create(
            {"channelID": channel, "sessionID": session_id})

    def types(self):
        return [item["type"] for item in baton.integration_events_all()]


class EventStoreTest(EventTestBase):
    def test_first_connect_resets(self):
        # since を渡さない＝初回接続。履歴を流さず全量同期を促す。
        self.assertEqual(([], True), baton.integration_events_since(None))
        baton.integration_event("message.created", SID)      # id 1
        baton.integration_event("question.created", SID)     # id 2
        self.assertEqual(([], True), baton.integration_events_since(None))
        # since=0 は「0 まで読んだ」。保持中の全件が取り直せる。
        events, reset = baton.integration_events_since(0)
        self.assertFalse(reset)
        self.assertEqual(2, len(events))
        # 既読の次から取り直せる
        events, reset = baton.integration_events_since(1)
        self.assertFalse(reset)
        self.assertEqual(["question.created"], [e["type"] for e in events])
        # 既読より後は取りこぼしなし
        self.assertEqual(([], False), baton.integration_events_since(2))
        # baton の再起動（連番が巻き戻った）も全量同期
        self.assertEqual(([], True), baton.integration_events_since(99))

    def test_gap_before_oldest_resets(self):
        total = baton.INTEGRATION_EVENT_MAX + 5
        for _ in range(total):
            baton.integration_event("message.updated", SID)
        oldest = baton.integration_events_all()[0]["id"]
        # 保持範囲より前から再開＝取りこぼし
        self.assertEqual(([], True), baton.integration_events_since(oldest - 2))
        # 保持範囲の端（ oldest - 1 ）なら取りこぼしなし
        events, reset = baton.integration_events_since(oldest - 1)
        self.assertFalse(reset)
        self.assertEqual(baton.integration_events_all(), events)
        # 履歴の上限は守られる
        self.assertEqual(baton.INTEGRATION_EVENT_MAX,
                         len(baton.integration_events_all()))

    def test_bad_since_is_treated_as_fresh(self):
        baton.integration_event("message.created", SID)
        self.assertEqual(([], True), baton.integration_events_since("x"))


class TickTest(EventTestBase):
    def setUp(self):
        super().setUp()
        self.oc = FakeOC(messages={}, active=[])
        self.calls = []

        def oc(method, path, body=None, timeout=120):
            self.calls.append((str(path), baton.wake_wanted()))
            return self.oc(method, path, body, timeout)

        baton.oc_request = oc
        self.binding = self.bind()

    def test_unbound_session_is_ignored(self):
        self.oc.messages["ses_other"] = [assistant("見えない", "msg_1")]
        baton.integration_events_tick()
        self.assertEqual([], baton.integration_events_all())
        # 接続されていないセッションは上流にすら問わない
        self.assertFalse(any("ses_other" in path for path, _wake in self.calls))

    def test_first_tick_only_baselines_history(self):
        self.oc.messages[SID] = [assistant("接続前の応答", "msg_1")]
        baton.integration_events_tick()
        # 接続前の履歴はイベントにしない（Discord へ流さない）
        self.assertEqual([], baton.integration_events_all())

    def test_new_message_is_reported_once(self):
        self.oc.messages[SID] = []
        baton.integration_events_tick()
        self.oc.messages[SID] = [assistant("応答しました", "msg_2")]
        baton.integration_events_tick()
        self.assertEqual(["message.created"], self.types())
        self.assertEqual("msg_2", baton.integration_events_all()[0]["message"]["id"])
        # 同じ内容でも2 回目は出ない
        baton.integration_events_tick()
        self.assertEqual(["message.created"], self.types())

    def test_updated_message_is_reported(self):
        self.oc.messages[SID] = [assistant("途中まで", "msg_2")]
        baton.integration_events_tick()
        self.oc.messages[SID] = [assistant("途中まで、そして完成", "msg_2")]
        baton.integration_events_tick()
        self.assertEqual(["message.updated"], self.types())

    def test_question_lifecycle(self):
        baton.integration_events_tick()
        self.oc.messages[SID] = [question("msg_q")]
        baton.integration_events_tick()
        self.assertEqual(["message.created", "question.created"], self.types())
        self.oc.messages[SID] = [question("msg_q", executed=True)]
        baton.integration_events_tick()
        self.assertEqual(["message.created", "question.created",
                          "question.resolved"], self.types())

    def test_error_is_reported_once(self):
        baton.integration_events_tick()
        self.oc.messages[SID] = [failed("msg_e")]
        baton.integration_events_tick()
        self.assertEqual(["message.created", "session.error"], self.types())
        baton.integration_events_tick()
        self.assertEqual(["message.created", "session.error"], self.types())

    def test_running_transition_reports_status_and_completion(self):
        self.oc.active = [SID]
        baton.integration_events_tick()
        self.assertEqual([], self.types())
        self.oc.active = []
        # active の結果は2秒キャッシュされる（本番の間引き）。差を見るため外す。
        baton._ACTIVE_CACHE["at"] = 0.0
        baton.integration_events_tick()
        self.assertEqual(["session.status", "message.completed"], self.types())
        events = baton.integration_events_all()
        self.assertFalse(events[0]["running"])

    def test_tick_does_not_wake_pod(self):
        self.oc.messages[SID] = [assistant("応答", "msg_1")]
        baton.wake_context(True)  # 直前の利用者の操作が立ったままでも落とす
        baton.integration_events_tick()
        self.assertFalse(baton.wake_wanted())
        self.assertTrue(self.calls, "上流は見ている")
        self.assertTrue(all(wake is False for _path, wake in self.calls))

    def test_unlinked_session_forgets_snapshot(self):
        baton.integration_events_tick()
        self.assertIn(SID, baton._INTEGRATION_SNAPSHOT)
        baton.discord_binding_delete(self.binding["id"])
        baton.integration_events_tick()
        self.assertEqual({}, baton._INTEGRATION_SNAPSHOT)


class SseHttpTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("BATON_DB_HOST", None)
        baton.integration_events_clear()
        self.addCleanup(baton.integration_events_clear)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
        self.server.directory = tempfile.mkdtemp(prefix="baton-events-http-")
        self.server.token = ""
        self.server.require_email = ""
        self.server.oidc = None
        self.server.cors = []
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.connections = []
        self.addCleanup(self._close_all)

    def _close_all(self):
        for conn in self.connections:
            try:
                conn.close()
            except OSError:
                pass

    def open_stream(self, since=None):
        """since を渡さない＝初回接続（reset が返る）。"""
        conn = http.client.HTTPConnection("127.0.0.1",
                                          self.server.server_address[1], timeout=5)
        path = "/integrations/events"
        if since is not None:
            path += "?since=%d" % since
        conn.request("GET", path)
        response = conn.getresponse()
        self.connections.append(conn)
        return conn, response

    def read_event(self, response, limit=6):
        """1 つのイベントブロック（空行まで）を読んで行のリストで返す。"""
        lines = []
        for _ in range(limit):
            raw = response.fp.readline()
            if not raw:
                break
            line = raw.decode("utf-8").rstrip("\r\n")
            if line == "":
                break
            lines.append(line)
        return lines

    def test_first_connect_gets_reset(self):
        _conn, response = self.open_stream()
        self.assertEqual(200, response.status)
        self.assertEqual("text/event-stream; charset=utf-8",
                         response.getheader("Content-Type"))
        lines = self.read_event(response)
        self.assertEqual("event: reset", lines[0])
        # reset には次の再開位置（今の連番）が入る
        self.assertEqual(0, json.loads(lines[1][len("data: "):])["seq"])

    def test_event_carries_id_type_and_data(self):
        _conn, response = self.open_stream()
        self.read_event(response)  # reset
        baton.integration_event("message.created", SID,
                                {"message": {"id": "msg_9"}})
        ident, etype, data = self.read_event(response)
        self.assertEqual("id: 1", ident)
        self.assertEqual("event: message.created", etype)
        payload = json.loads(data[len("data: "):])
        self.assertEqual(SID, payload["sessionID"])
        self.assertEqual("msg_9", payload["message"]["id"])

    def test_replay_from_cursor_skips_old_events(self):
        baton.integration_event("message.created", SID)
        baton.integration_event("question.created", SID)
        _conn, response = self.open_stream(1)  # 1 件目は読んだ想定
        # reset は出ない（取りこぼしていない）
        ident, etype, _data = self.read_event(response)
        self.assertEqual("id: 2", ident)
        self.assertEqual("event: question.created", etype)

    def test_stream_ends_when_shutting_down(self):
        _conn, response = self.open_stream()
        self.read_event(response)  # reset
        self.server.shutting_down = True
        baton.integration_event("session.status", SID)  # 起きてもらう
        self.assertEqual(b"", response.fp.readline())


if __name__ == "__main__":
    unittest.main()
