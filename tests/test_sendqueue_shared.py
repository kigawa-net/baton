"""送信待ちを2つの pod で共有する経路（DB モード）。

baton を2つ読み込み、同じ共有ストアを使わせて「受けた pod」と「届ける pod
（リーダー）」が別でも届くこと、二重に送られないことを確かめる。
"""
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "baton"))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


POD_A = load("baton_sq_pod_a")
POD_B = load("baton_sq_pod_b")
PATH = "baton/send-queue.json"


class SharedQueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = {}
        self.reads = 0
        self.lock = threading.Lock()  # MariaDB の GET_LOCK の代わり
        for name, pod in (("a", POD_A), ("b", POD_B)):
            pod.PROMPT_IDS.clear()
            pod._SEND_QUEUE_COUNTS.update(at=0.0, value={})
            for key, value in {
                "CONFIG_DIR": self.dir / name,
                "db_enabled": lambda: True,
                "asset_get": self.get,
                "asset_put": lambda path, data, mode=0: self.store.__setitem__(path, bytes(data)),
                "_db_get_lock": lambda name, timeout: self.lock.acquire(),
                "_db_release_lock": lambda name: self.lock.release(),
                "_db_end": lambda ok=True: None,
                "load_backends": lambda: None,
                "coldstart_pod_up": lambda name, timeout=3.0: True,
            }.items():
                patch = mock.patch.object(pod, key, value)
                patch.start()
                self.addCleanup(patch.stop)

    def get(self, path):
        self.reads += 1
        return self.store.get(path)

    def execute(self, pod, **kwargs):
        patch = mock.patch.object(pod, "execute_prompt", **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def enqueue(self, pod, text="こんにちは", **fields):
        return pod.enqueue_prompt({"sessionID": "ses_a", **fields}, "/work", text)

    def state(self):
        return json.loads(self.store[PATH])

    def test_leader_delivers_what_the_other_pod_queued(self):
        reply = self.enqueue(POD_A, pendingId="pending-1")
        self.assertEqual(POD_B.list_send_queue()["queue"][0]["id"], reply["queueID"])
        execute = self.execute(POD_B, return_value={"itemID": "msg_x", "sessionID": "ses_a"})
        POD_B.send_queue_tick("/work")
        self.assertEqual(execute.call_args.args[0]["text"], "こんにちは")
        self.assertEqual(POD_A.list_send_queue()["queue"], [])
        # 本文の写しを pod のファイルに残さない
        self.assertFalse((self.dir / "a").exists())
        self.assertFalse((self.dir / "b").exists())

    def test_retry_from_browser_after_other_pod_delivered_is_not_sent_again(self):
        self.enqueue(POD_A, pendingId="pending-1")
        self.execute(POD_B, return_value={"itemID": "msg_x", "sessionID": "ses_a"})
        POD_B.send_queue_tick("/work")
        self.assertEqual(POD_A.queued_prompt("pending-1"),
                         {"itemID": "msg_x", "sessionID": "ses_a", "duplicate": True})
        self.assertIsNone(POD_A.queued_prompt("pending-2"))
        # 配達済みの記録も 24 時間で消える
        with mock.patch.object(POD_B.time, "time",
                               return_value=self.state()["sent"][0]["at"] + 24 * 3600 + 1):
            POD_B.send_queue_tick("/work")
        self.assertEqual(self.state()["sent"], [])

    def test_two_leaders_send_once_and_cancel_is_refused_while_sending(self):
        queue_id = self.enqueue(POD_A)["queueID"]
        other = self.execute(POD_A, side_effect=AssertionError("二重送信"))

        def sending(body, directory):
            # 送信の途中でリーダーが交代し、もう片方も配達を始めた
            POD_A.send_queue_tick("/work")
            with self.assertRaises(POD_A.RelayError) as caught:
                POD_A.cancel_send_queue(queue_id)
            self.assertEqual(caught.exception.status, 409)
            return {}

        first = self.execute(POD_B, side_effect=sending)
        POD_B.send_queue_tick("/work")
        first.assert_called_once()
        other.assert_not_called()
        self.assertEqual(self.state()["queue"], [])

    def test_order_is_kept_while_other_pod_is_sending_the_first(self):
        self.enqueue(POD_A, "first")
        self.enqueue(POD_A, "second")
        other = self.execute(POD_A, return_value={})
        sent = []

        def sending(body, directory):
            sent.append(body["text"])
            if body["text"] == "first":
                POD_A.send_queue_tick("/work")  # second を追い越させない
            return {}

        self.execute(POD_B, side_effect=sending)
        POD_B.send_queue_tick("/work")
        self.assertEqual(sent, ["first", "second"])
        other.assert_not_called()

    def test_crash_while_sending_is_resent_with_the_same_ids(self):
        POD_A.enqueue_prompt({"newSession": True}, "/work", "新規")

        class Crash(BaseException):
            pass

        died = self.execute(POD_A, side_effect=Crash)
        with self.assertRaises(Crash):
            POD_A.send_queue_tick("/work")
        first = died.call_args.args[0]
        execute = self.execute(POD_B, return_value={})
        POD_B.send_queue_tick("/work")
        execute.assert_not_called()  # 印が生きている間は待つ
        at = self.state()["queue"][0]["claim"]["at"]
        with mock.patch.object(POD_B.time, "time",
                               return_value=at + POD_B.SEND_QUEUE_CLAIM_TTL + 1):
            POD_B.send_queue_tick("/work")
        second = execute.call_args.args[0]
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(second["newSessionID"], first["newSessionID"])
        self.assertRegex(first["newSessionID"], r"^ses_[0-9a-f]{12}[0-9A-Za-z]{14}$")
        self.assertEqual(self.state()["queue"], [])

    def test_503_releases_claim_so_the_next_tick_can_retry(self):
        self.enqueue(POD_A)
        self.execute(POD_B, side_effect=POD_B.RelayError("down", 503))
        POD_B.send_queue_tick("/work")
        item, = self.state()["queue"]
        self.assertNotIn("claim", item)
        execute = self.execute(POD_A, return_value={})
        POD_A.send_queue_tick("/work")
        self.assertEqual(execute.call_args.args[0]["id"], item["promptID"])
        self.assertEqual(self.state()["queue"], [])

    def test_failed_new_session_prompt_is_recorded(self):
        POD_A.enqueue_prompt({"newSession": True}, "/work", "新規")
        self.execute(POD_B, side_effect=POD_B.RelayError("bad", 400))
        POD_B.send_queue_tick("/work")
        self.assertEqual(self.state()["queue"], [])
        self.assertIsNone(self.state()["failures"][0]["sessionID"])

    def test_concurrent_enqueue_from_both_pods_loses_nothing(self):
        threads = [threading.Thread(target=self.enqueue, args=(pod, f"{n}-{i}"))
                   for n, pod in (("a", POD_A), ("b", POD_B)) for i in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len({item["text"] for item in self.state()["queue"]}), 40)

    def test_counts_are_shared_and_batched(self):
        self.enqueue(POD_A)
        self.reads = 0
        self.assertEqual([POD_B.queued_count_for_session("ses_a") for _ in range(50)], [1] * 50)
        self.assertEqual(self.reads, 1)

    def test_broken_or_unavailable_store_never_drops_the_queue(self):
        self.store[PATH] = b"{broken"
        with self.assertRaises(ValueError):
            self.enqueue(POD_A)
        self.assertEqual(self.store[PATH], b"{broken")
        self.assertIsNone(POD_A.queued_prompt("pending-1"))
        with mock.patch.object(POD_A, "asset_get", side_effect=POD_A.RelayError("db", 503)):
            self.assertIsNone(POD_A.queued_prompt("pending-1"))
            self.assertEqual(POD_A.queued_count_for_session("ses_a"), 0)
            with self.assertRaises(POD_A.RelayError):
                self.enqueue(POD_A)

    def test_create_session_passes_the_fixed_id(self):
        with mock.patch.object(POD_A, "default_model", return_value=None), \
                mock.patch.object(POD_A, "oc_request",
                                  return_value={"data": {"id": "ses_fixed"}}) as request:
            POD_A.choose_session("/work", new_session=True, new_session_id="ses_fixed")
        self.assertEqual(request.call_args.args[2]["id"], "ses_fixed")


if __name__ == "__main__":
    unittest.main()
