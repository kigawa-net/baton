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
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton._auth_avoid_until = {}
baton._deprecated_models = {}
baton.AUTO_RETURN.clear()
baton.ASYNC_WATCH.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


def msg(kind, error_type, text, provider=None, model=None, created=None):
    message = {"type": kind, "id": "msg_err",
               "time": {"created": int(created if created is not None
                                       else time.time() * 1000)}}
    if error_type:
        message["error"] = {"type": error_type, "message": text}
    if provider:
        message["model"] = {"providerID": provider, "id": model}
    if kind == "idle":
        message["outcome"] = "failed"
    return message


class PreviousModelTest(unittest.TestCase):
    def test_borrows_model_from_matching_assistant_error(self):
        assistant = msg("assistant", "provider.rate-limit", "quota exhausted",
                        "xiaomi-token-plan-sgp", "mimo-v2.6-flash")
        idle = msg("idle", "provider.rate-limit", "quota exhausted")
        out = baton._with_previous_model(idle, [assistant])
        self.assertEqual(out["model"], {"providerID": "xiaomi-token-plan-sgp",
                                        "id": "mimo-v2.6-flash"})
        self.assertEqual(idle.get("model"), None)  # 元は変えない

    def test_ignores_different_error_and_keeps_existing_model(self):
        assistant = msg("assistant", "provider.quota", "other error",
                        "p1", "m1")
        idle = msg("idle", "provider.rate-limit", "quota exhausted")
        self.assertIs(baton._with_previous_model(idle, [assistant]), idle)
        with_model = msg("idle", "provider.rate-limit", "quota exhausted",
                         "p2", "m2")
        self.assertIs(baton._with_previous_model(with_model, [assistant]),
                      with_model)


class LimitLadderTest(unittest.TestCase):
    """解除時刻の無い上限が再発したら 6h → 12h → 24h に延ばす。"""

    def setUp(self):
        self.orig = dict(baton._limit_state)
        baton._limit_state = {"providers": {}, "models": {}}
        self.addCleanup(setattr, baton, "_limit_state", self.orig)

    def test_repeated_quota_exhausted_escalates(self):
        now = int(time.time() * 1000)
        times = [now - 1800_000, now - 1200_000, now - 600_000]
        expected = [6 * 3600 * 1000, 12 * 3600 * 1000, 24 * 3600 * 1000]
        for t, dur in zip(times, expected):
            message = msg("assistant", "provider.rate-limit", "quota exhausted",
                          "xiaomi-token-plan-sgp", "mimo-v2.6-flash",
                          created=t)
            self.assertTrue(baton.note_limit_error(message))
            self.assertEqual(
                baton._limit_state["providers"]["xiaomi-token-plan-sgp"],
                t + dur)


class IdleAsyncLimitTest(unittest.TestCase):
    """idle 行（model なし）でも assistant 行の model で上限を記録して逃がす。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton.AUTO_RETURN.clear()
        baton.ASYNC_WATCH.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def _oc(self, messages, current=None, models=None):
        state = {
            "current": current or {"providerID": "xiaomi-token-plan-sgp",
                                   "id": "mimo-v2.6-flash"},
            "models": models if models is not None else [
                {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
                {"providerID": "alibaba-token-plan", "id": "deepseek-v4.1-flash"},
            ],
            "prompts": [], "switches": [],
        }

        def fake(method, path, body=None, timeout=120):
            if path.startswith("/api/session/ses_1/message"):
                return {"data": [dict(m) for m in messages]}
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

    def test_resends_and_records_provider_limit_from_idle_row(self):
        assistant = msg("assistant", "provider.rate-limit", "quota exhausted",
                        "xiaomi-token-plan-sgp", "mimo-v2.6-flash")
        idle = msg("idle", "provider.rate-limit", "quota exhausted")
        branch = self._oc([idle, assistant])
        baton.watch_async_failure("ses_1", {"text": "hi", "delivery": "queue"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(baton.async_watch_tick(now_ms=watch_at + 6000), 1)
        self.assertEqual(len(branch["prompts"]), 1)
        self.assertEqual(branch["switches"],
                         [{"providerID": "alibaba-token-plan",
                           "id": "deepseek-v4.1-flash"}])
        # プロバイダ全体の上限が記録される（毎時の再試行を止める）。
        self.assertTrue(baton.is_model_limited("xiaomi-token-plan-sgp",
                                               "mimo-v2.6-flash"))
        self.assertIn("xiaomi-token-plan-sgp", baton.limit_state()["providers"])
        self.assertEqual(baton.ASYNC_WATCH["ses_1"]["attempts"], 1)

    def test_manual_switch_records_failed_provider_not_current(self):
        assistant = msg("assistant", "provider.rate-limit", "quota exhausted",
                        "xiaomi-token-plan-sgp", "mimo-v2.6-flash")
        idle = msg("idle", "provider.rate-limit", "quota exhausted")
        branch = self._oc(
            [idle, assistant],
            current={"providerID": "alibaba-token-plan",
                     "id": "deepseek-v4.1-flash"})
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(baton.async_watch_tick(now_ms=watch_at + 6000), 0)
        self.assertEqual(branch["prompts"], [])
        self.assertTrue(baton.is_model_limited("xiaomi-token-plan-sgp",
                                               "mimo-v2.6-flash"))
        self.assertFalse(baton.is_model_limited("alibaba-token-plan",
                                                "deepseek-v4.1-flash"))


class IdleSwitchIfBlockedTest(unittest.TestCase):
    """送信前の確認でも idle 行の model なし失敗を扱える。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        self.orig_file = baton.MODELS_FILE
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_auth = dict(baton._auth_avoid_until)
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton._avoid_until = {}
        baton._auth_avoid_until = {}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(baton.AUTO_RETURN.clear)

    def _patch(self, messages, current, models):
        state = {"current": dict(current), "switches": []}

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(state["current"])}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": [dict(messages[0])]}
            if path == "/api/session/ses_1/message?limit=3&order=desc":
                return {"data": [dict(m) for m in messages]}
            if path == "/api/session/ses_1/model":
                model = (body or {}).get("model") or {}
                state["switches"].append(model)
                state["current"] = dict(model)
                return {"data": {}}
            if path == "/api/model":
                return {"data": [dict(m) for m in models]}
            if path == "/api/config":
                return []
            if path == "/api/experimental/usage/limits":
                return {}
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake
        return state

    def test_limit_from_idle_row_switches_with_deadline(self):
        assistant = msg("assistant", "provider.rate-limit", "quota exhausted",
                        "xiaomi-token-plan-sgp", "mimo-v2.6-flash")
        idle = msg("idle", "provider.rate-limit", "quota exhausted")
        state = self._patch(
            [idle, assistant],
            {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
            [{"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
             {"providerID": "alibaba-token-plan", "id": "deepseek-v4.1-flash"}])
        out = baton.switch_if_blocked("ses_1")
        self.assertIsNotNone(out)
        self.assertEqual(out["to"], "alibaba-token-plan/deepseek-v4.1-flash")
        self.assertIn("retryAt", out)
        self.assertTrue(baton.is_model_limited("xiaomi-token-plan-sgp",
                                               "mimo-v2.6-flash"))
        self.assertEqual(state["switches"],
                         [{"providerID": "alibaba-token-plan",
                           "id": "deepseek-v4.1-flash"}])

    def test_auth_from_idle_row_switches_provider(self):
        assistant = msg("assistant", "provider.auth", "身份验证失败。",
                        "zai-coding-plan", "glm-5.4")
        idle = msg("idle", "provider.auth", "身份验证失败。")
        state = self._patch(
            [idle, assistant],
            {"providerID": "zai-coding-plan", "id": "glm-5.4"},
            [{"providerID": "zai-coding-plan", "id": "glm-5.4"},
             {"providerID": "alibaba-token-plan", "id": "deepseek-v4.1-flash"}])
        out = baton.switch_if_blocked("ses_1")
        self.assertIsNotNone(out)
        self.assertEqual(out["reason"], "auth")
        self.assertEqual(out["to"], "alibaba-token-plan/deepseek-v4.1-flash")
        self.assertTrue(baton.is_avoided("zai-coding-plan"))
        self.assertEqual(state["switches"],
                         [{"providerID": "alibaba-token-plan",
                           "id": "deepseek-v4.1-flash"}])


if __name__ == "__main__":
    unittest.main()
