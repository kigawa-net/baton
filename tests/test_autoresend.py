import importlib.machinery
import importlib.util
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

MONTHLY = ("[429] リクエストが失敗しました（muse-spark-1.3-contributor）: "
           "OpenCode Go monthly usage limit reached. Switch to a free model, "
           "or turn on Extra Usage on the Go page in OpenCode Console to keep going.")


class AutoResendTest(unittest.TestCase):
    """非同期の上限エラー（prompt は受理され、後からセッションに現れる 429）で
    別モデルへ切り替えて同じ内容を自動で送り直す。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        baton._limit_state = {"providers": {}, "models": {}}
        baton.AUTO_RETURN.clear()
        baton.ASYNC_WATCH.clear()
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def _oc(self, newest, current=None, models=None):
        """最新メッセージが newest になる偽 OpenCode。送信履歴を返す。"""
        state = {
            "current": current or {"providerID": "opencode-go", "id": "a"},
            "models": models if models is not None else [
                {"providerID": "opencode-go", "id": "a"},
                {"providerID": "p2", "id": "b"},
            ],
            "prompts": [],
            "switches": [],
        }

        def fake(method, path, body=None, timeout=120):
            if path.startswith("/api/session/ses_1/message"):
                return {"data": [newest] if newest else []}
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(state["current"])}}
            if path == "/api/session/ses_1/model":
                model = (body or {}).get("model") or {}
                state["switches"].append(model)
                state["current"] = dict(model)
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                state["prompts"].append(body)
                return {"data": {"id": "msg_2"}}
            if path == "/api/model":
                return {"data": [dict(m) for m in state["models"]]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        return state

    def _error(self, model=("opencode-go", "a"), text=MONTHLY,
               etype="provider.go-limit", kind="assistant", created=None):
        return {"type": kind, "id": "msg_err",
                "model": {"providerID": model[0], "id": model[1]},
                "error": {"type": etype, "message": text},
                "time": {"created": created or int(time.time() * 1000)}}

    def _tick(self, watch_at, advance_ms=6000):
        return baton.async_watch_tick(now_ms=watch_at + advance_ms)

    def test_resends_on_async_limit_error(self):
        branch = self._oc(self._error())
        baton.watch_async_failure("ses_1", {"text": "hi", "id": "msg_1",
                                            "delivery": "queue"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 1)
        self.assertEqual(len(branch["prompts"]), 1)
        sent = branch["prompts"][0]
        self.assertEqual(sent["text"], "hi")
        # 同じメッセージ id で再送しない（重複扱いになるため）
        self.assertNotIn("id", sent)
        self.assertNotIn("delivery", sent)
        self.assertEqual(sent["metadata"]["autoResend"]["from"], "opencode-go/a")
        self.assertEqual(sent["metadata"]["autoResend"]["to"], "p2/b")
        self.assertEqual(branch["switches"],
                         [{"providerID": "p2", "id": "b"}])
        # 上限は記録され、切り替え先から戻す予定も残る。
        self.assertTrue(baton.is_model_limited("opencode-go", "a"))
        self.assertEqual(baton.AUTO_RETURN.get("ses_1", {}).get("to"), "p2/b")
        # 再送の成否を見張るため登録し直す。
        self.assertEqual(baton.ASYNC_WATCH["ses_1"]["attempts"], 1)

    def test_non_limit_error_is_not_resent(self):
        branch = self._oc(self._error(text="connection reset", etype="provider.error"))
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertNotIn("ses_1", baton.ASYNC_WATCH)

    def test_success_drops_the_watch(self):
        branch = self._oc({"type": "assistant", "finish": "stop",
                           "model": {"providerID": "opencode-go", "id": "a"},
                           "content": [{"type": "text", "text": "done"}],
                           "time": {"created": int(time.time() * 1000)}})
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertNotIn("ses_1", baton.ASYNC_WATCH)

    def test_success_clears_escalation_strikes_for_the_provider(self):
        # 推論が成功した証拠（エラーの無い assistant 応答）が得られたら、
        # 推測で延ばした段階を戻す。上限の期限自体は並行記録と競合するので消さない。
        baton._limit_state["strikes"] = {
            "opencode-go": {"n": 2, "at": int(time.time() * 1000)},
            "p2": {"n": 1, "at": int(time.time() * 1000)},
        }
        self._oc({"type": "assistant", "finish": "stop",
                  "model": {"providerID": "opencode-go", "id": "a"},
                  "content": [{"type": "text", "text": "done"}],
                  "time": {"created": int(time.time() * 1000)}})
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertNotIn("opencode-go", baton._limit_state.get("strikes") or {})
        self.assertIn("p2", baton._limit_state.get("strikes") or {})

    def test_user_message_only_keeps_waiting(self):
        branch = self._oc({"type": "user", "text": "hi",
                           "time": {"created": int(time.time() * 1000)}})
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertIn("ses_1", baton.ASYNC_WATCH)
        self.assertEqual(branch["prompts"], [])

    def test_stops_after_max_attempts(self):
        branch = self._oc(self._error())
        baton.ASYNC_WATCH["ses_1"] = {"at": int(time.time() * 1000) - 6000,
                                      "payload": {"text": "hi"},
                                      "attempts": baton.ASYNC_RESEND_MAX}
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertTrue(baton.is_model_limited("opencode-go", "a"))
        self.assertNotIn("ses_1", baton.ASYNC_WATCH)

    def test_no_resend_when_user_changed_model(self):
        # エラーは opencode-go/a だが、セッションは既に p2/b に変わっている。
        branch = self._oc(self._error(), current={"providerID": "p2", "id": "b"})
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertEqual(branch["switches"], [])
        self.assertNotIn("ses_1", baton.ASYNC_WATCH)

    def test_no_alternative_drops_quietly(self):
        branch = self._oc(self._error(),
                          models=[{"providerID": "opencode-go", "id": "a"}])
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertNotIn("ses_1", baton.ASYNC_WATCH)

    def test_stale_error_before_send_is_ignored(self):
        old = int(time.time() * 1000) - 60_000
        branch = self._oc(self._error(created=old))
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertIn("ses_1", baton.ASYNC_WATCH)

    def test_watch_expires(self):
        self._oc(self._error())
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(baton.async_watch_tick(now_ms=watch_at + baton.ASYNC_WATCH_TTL_MS + 1), 0)
        self.assertNotIn("ses_1", baton.ASYNC_WATCH)

    def test_idle_failed_error_also_resends(self):
        branch = self._oc(self._error(kind="idle", etype="", text=MONTHLY))
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 1)
        self.assertEqual(len(branch["prompts"]), 1)

    def test_prompt_registers_the_watch(self):
        current = {"providerID": "p2", "id": "b"}

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(current)}}
            if path == "/api/session/ses_1/prompt":
                return {"data": {"id": "msg_1"}}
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
        handler.server = SimpleNamespace(directory="/tmp")
        handler.prompt({"sessionID": "ses_1", "text": "hi"})
        self.assertIn("ses_1", baton.ASYNC_WATCH)
        self.assertEqual(baton.ASYNC_WATCH["ses_1"]["payload"]["text"], "hi")


if __name__ == "__main__":
    unittest.main()
