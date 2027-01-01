"""停止中の送信を保存し、復帰後に取り出す経路。"""
import importlib.machinery
import importlib.util
import io
import json
import stat
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_sendqueue", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
# import 時の load_routing_state() が、baton を動かしている環境の実記録
# （廃止モデルなど。pod や dev では routing.json が実在する）を読むことが
# ある。テストは空の状態から始める。
baton._deprecated_models.clear()
baton._auth_avoid_until.clear()


class SendQueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name
        self.config = Path(tmp.name) / "baton"
        self.file = self.config / "send-queue.json"
        baton.PROMPT_IDS.clear()
        self.addCleanup(baton.PROMPT_IDS.clear)
        self.patch("CONFIG_DIR", self.config)
        self.patch("expand_shortcut", side_effect=lambda text, directory: (text, None))
        self.patch("restore_fork_notice")
        for name in ("switch_if_limited", "switch_if_blocked", "maybe_return_model",
                     "switch_if_preferred", "watch_async_failure"):
            self.patch(name, return_value=None)
        self.patch("load_backends", return_value=None)
        self.probe = self.patch("coldstart_pod_up", return_value=False)
        self.upstream = self.patch("oc_request", side_effect=baton.RelayError(
            "起動中", 503, {"waking": True}))
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=self.directory, token="",
                                              require_email="", oidc=None)
        self.handler.note_model_ok = mock.Mock()
        self.handler.send_payload = mock.Mock()
        self.handler.log_error = mock.Mock()

    def patch(self, name, *args, **kwargs):
        patch = mock.patch.object(baton, name, *args, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def request(self, method, path, body=None):
        self.handler.send_payload.reset_mock()
        self.handler.path = path
        self.handler.command = method
        raw = json.dumps(body).encode() if body is not None else b""
        self.handler.headers = {"Content-Length": str(len(raw))}
        self.handler.rfile = io.BytesIO(raw)
        getattr(self.handler, "do_" + method)()
        return self.handler.send_payload.call_args.args

    def post(self, text="こんにちは", **fields):
        return self.request("POST", "/prompt", {"text": text, "sessionID": "ses_a", **fields})

    def test_queues_503_and_lists_private_file(self):
        status, reply = self.post(delivery="queue", resume=True, id="msg_original")
        self.assertEqual(status, 200)
        self.assertEqual(reply, {"queued": True, "sessionID": "ses_a", "queueID": reply["queueID"]})
        status, state = self.request("GET", "/send-queue")
        self.assertEqual(status, 200)
        self.assertEqual(state, json.loads(self.file.read_text()))
        item, = state["queue"]
        self.assertEqual(item["id"], reply["queueID"])
        self.assertEqual(item["directory"], self.directory)
        self.assertEqual(item["text"], "こんにちは")
        self.assertEqual(item["delivery"], "queue")
        self.assertEqual(item["attempts"], 0)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)

    def test_pending_id_deduplicates_after_memory_cache_is_cleared(self):
        first = self.post(pendingId="pending-1")
        baton.PROMPT_IDS.clear()
        self.upstream.side_effect = AssertionError("queued prompt reached upstream")
        self.assertEqual(self.post(pendingId="pending-1"), first)
        self.assertEqual(len(baton.list_send_queue()["queue"]), 1)

    def test_probes_each_backend_and_sends_in_session_order_only_when_up(self):
        self.post("first", pendingId="pending-1", delivery="queue", id="msg_original")
        self.post("second", pendingId="pending-2")
        self.post("other", sessionID="ses_b")
        cfg = {"backends": {"a": {}, "b": {}}, "order": ["a", "b"]}
        self.patch("load_backends", return_value=cfg)
        self.patch("backend_for_session", side_effect=lambda cfg, ses: ses[-1])
        self.probe.side_effect = lambda name: name == "a"
        wake_async = self.patch("coldstart_wake_async", return_value=False)
        execute = self.patch("execute_prompt", return_value={})
        baton.send_queue_tick(self.directory)
        self.assertEqual(self.probe.call_args_list, [mock.call("a"), mock.call("b")])
        # 上がっていない backend（ses_b の "b"）は裏側で起こして次回に回す
        wake_async.assert_called_once_with("b")
        self.assertEqual([call.args[0]["text"] for call in execute.call_args_list],
                         ["first", "second"])
        body, directory = execute.call_args_list[0].args
        self.assertEqual(directory, self.directory)
        self.assertEqual(body, {"text": "first", "sessionID": "ses_a",
                                "directory": self.directory, "delivery": "queue",
                                "id": "msg_original", "pendingId": "pending-1"})
        self.assertEqual([item["text"] for item in baton.list_send_queue()["queue"]], ["other"])

    def test_replays_through_real_execute_prompt(self):
        self.post(pendingId="pending-1")
        self.probe.return_value = True
        self.upstream.side_effect = None
        self.upstream.return_value = {"data": {"id": "msg_sent"}}
        self.patch("limit_state", return_value={"providers": {}, "models": {}})
        # 預けたときに決めた ID で送る（届いたか不明なときの送り直しで二重にしない）。
        prompt_id = baton.list_send_queue()["queue"][0]["promptID"]
        self.assertRegex(prompt_id, r"^msg_[0-9a-f]{12}[0-9A-Za-z]{14}$")
        baton.send_queue_tick(self.directory)
        self.assertEqual(baton.list_send_queue()["queue"], [])
        self.upstream.assert_called_with(
            "POST", "/api/session/ses_a/prompt",
            {"text": "こんにちは", "delivery": "queue", "id": prompt_id})
        self.assertEqual(self.post(pendingId="pending-1")[1]["itemID"], "msg_sent")
        self.assertEqual(self.upstream.call_count, 2)

    def test_retry_503_blocks_following_entries_and_terminal_error_is_recorded(self):
        self.post("first")
        self.post("second")
        self.probe.return_value = True
        execute = self.patch("execute_prompt", side_effect=baton.RelayError("down again", 503))
        baton.send_queue_tick(self.directory)
        first, second = baton.list_send_queue()["queue"]
        self.assertEqual((first["attempts"], second["attempts"]), (1, 0))
        self.assertEqual(first["lastError"], "down again")
        execute.assert_called_once()
        execute.side_effect = [baton.RelayError("session deleted", 404), {}]
        baton.send_queue_tick(self.directory)
        state = baton.list_send_queue()
        self.assertEqual(state["queue"], [])
        failure, = state["failures"]
        self.assertEqual(failure["id"], first["id"])
        self.assertEqual(failure["attempts"], 2)
        self.assertEqual(failure["lastError"], "session deleted")

    def test_cancel(self):
        _, reply = self.post(pendingId="pending-1")
        queue_id = reply["queueID"]
        self.assertEqual(self.request("POST", "/send-queue/cancel", {"id": queue_id}),
                         (200, {"cancelled": True, "id": queue_id}))
        self.assertEqual(self.request("POST", "/send-queue/cancel", {"id": queue_id})[0], 404)
        self.assertEqual(baton.list_send_queue()["queue"], [])
        self.assertNotEqual(self.post(pendingId="pending-1")[1]["queueID"], queue_id)

    def test_expiry_discards_only_entries_older_than_24_hours(self):
        with mock.patch.object(baton.time, "time", return_value=100):
            self.post("old")
        with mock.patch.object(baton.time, "time", return_value=101):
            self.post("new")
        baton.send_queue_tick(self.directory, now=101 + 24 * 60 * 60)
        self.assertEqual([item["text"] for item in baton.list_send_queue()["queue"]], ["new"])

    def test_400_is_not_queued(self):
        self.upstream.side_effect = baton.RelayError("invalid", 400)
        self.assertEqual(self.post()[0], 400)
        self.assertFalse(self.file.exists())

    def test_ineligible_503_is_not_queued(self):
        resolve = self.patch("resolve_attachments", return_value=[])
        self.patch("clipboard_text", return_value="clipboard")
        self.patch("choose_session", return_value=("ses_a", "given"))
        for fields in ({"sessionID": None}, {"files": ["file"]},
                       {"urls": ["https://example.test/file"]}, {"clipboard": True}):
            with self.subTest(fields=fields):
                self.assertEqual(self.post(**fields)[0], 503)
        resolve.assert_any_call(["file"], self.directory)
        self.assertFalse(self.file.exists())

    def test_new_session_prompt_is_queued_and_replayed(self):
        # 新規セッション宛の送信も預かる。復帰後に session を作ってから送る。
        status, reply = self.post(sessionID=None, newSession=True, title="作業用")
        self.assertEqual(status, 200)
        self.assertEqual(reply, {"queued": True, "sessionID": None, "queueID": reply["queueID"]})
        item, = baton.list_send_queue()["queue"]
        self.assertNotIn("sessionID", item)
        self.assertTrue(item["newSession"])
        self.assertEqual(item["title"], "作業用")
        self.assertEqual(item["directory"], self.directory)
        # 復帰後: directory から割り当て先を決め、pod が上がっていれば送る。
        cfg = {"backends": {"a": {}}, "order": ["a"]}
        self.patch("load_backends", return_value=cfg)
        self.patch("backend_for_directory", return_value="a")
        self.probe.return_value = True
        execute = self.patch("execute_prompt", return_value={})
        baton.send_queue_tick(self.directory)
        body, directory = execute.call_args.args
        self.assertEqual(directory, self.directory)
        self.assertTrue(body["newSession"])
        self.assertEqual(body["directory"], self.directory)
        self.assertEqual(body["title"], "作業用")
        self.assertEqual(baton.list_send_queue()["queue"], [])

    def test_created_session_is_retargeted(self):
        # 作成だけ済んで送信が 503 のときは、そのセッションに宛先を固定する
        # （復帰後の再作成で二重にしない）。
        self.patch("choose_session", return_value=("ses_new", "new"))
        status, reply = self.post(sessionID=None, newSession=True)
        self.assertEqual(status, 200)
        item, = baton.list_send_queue()["queue"]
        self.assertEqual(item["sessionID"], "ses_new")
        self.assertNotIn("newSession", item)
        self.assertEqual(reply["sessionID"], "ses_new")

    def test_tick_kicks_wake_for_down_backend(self):
        # 待ちがある pod は、待ちが切り出して裏側で起こす（再起動で指示が
        # 消えても送信が流れるように）。
        self.post("hello", pendingId="pending-1")
        cfg = {"backends": {"a": {}}, "order": ["a"]}
        self.patch("load_backends", return_value=cfg)
        self.patch("backend_for_session", return_value="a")
        self.probe.return_value = False
        wake_async = self.patch("coldstart_wake_async", return_value=True)
        execute = self.patch("execute_prompt", return_value={})
        baton.send_queue_tick(self.directory)
        wake_async.assert_called_once_with("a")
        execute.assert_not_called()
        self.assertEqual(len(baton.list_send_queue()["queue"]), 1)

    def test_http_503_is_preserved(self):
        error = urllib.error.HTTPError("http://mock.invalid/api/info", 503, "down", {},
                                       io.BytesIO(b'{"message":"down"}'))
        with mock.patch.object(baton.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(baton.RelayError) as caught:
                baton._oc_request_to(("http://mock.invalid", "user", "pass"),
                                     "GET", "/api/info", None, 1)
        self.assertEqual(caught.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
