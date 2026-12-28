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
baton._auth_avoid_until = {}
baton._deprecated_models = {}
baton.AUTO_RETURN.clear()
baton.ASYNC_WATCH.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

UNAVAILABLE = "Model unavailable: xiaomi-token-plan-sgp/mimo-v2.6-flash"


def unavailable_message(provider="xiaomi-token-plan-sgp",
                        model="mimo-v2.6-flash", with_model=True,
                        kind="idle", text=UNAVAILABLE):
    message = {"type": kind, "id": "msg_err",
               "error": {"type": "provider.no-route", "message": text},
               "time": {"created": int(time.time() * 1000)}}
    if with_model:
        message["model"] = {"providerID": provider, "id": model}
    return message


class UnavailableDetectTest(unittest.TestCase):
    """利用不可（provider.no-route / Model unavailable）の検知と記録。"""

    def setUp(self):
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_state = dict(baton._limit_state)
        baton._avoid_until = {}
        baton._auth_avoid_until = {}
        baton._limit_state = {"providers": {}, "models": {}}
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def test_looks_like_model_unavailable(self):
        self.assertTrue(baton.looks_like_model_unavailable(UNAVAILABLE))
        self.assertTrue(baton.looks_like_model_unavailable("boom", "provider.no-route"))
        self.assertTrue(baton.looks_like_model_unavailable("[400] provider.no-route"))
        self.assertFalse(baton.looks_like_model_unavailable("quota exhausted",
                                                            "provider.quota"))
        self.assertFalse(baton.looks_like_model_unavailable("boom"))
        self.assertFalse(baton.looks_like_model_unavailable(None))

    def test_note_unavailable_error_avoids_only_that_model(self):
        self.assertTrue(baton.note_unavailable_error(unavailable_message()))
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertFalse(baton.is_avoided("xiaomi-token-plan-sgp", "other"))
        self.assertFalse(baton.is_avoided("opencode-go", "muse-spark"))
        self.assertFalse(baton.limits_active())
        self.assertFalse(baton.is_model_limited("xiaomi-token-plan-sgp",
                                                "mimo-v2.6-flash"))

    def test_note_from_text_without_model_field(self):
        # 履歴の idle 行は model を持たないことがある。文面から特定する。
        self.assertTrue(baton.note_unavailable_error(
            unavailable_message(with_model=False)))
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))

    def test_note_from_model_field_when_text_has_no_key(self):
        message = unavailable_message(text="provider.no-route")
        self.assertTrue(baton.note_unavailable_error(message))
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))

    def test_note_limit_error_records_unavailable_too(self):
        # 会話の履歴走査（note_limit_error）からも記録できる。
        self.assertTrue(baton.note_limit_error(unavailable_message()))
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))

    def test_expiry(self):
        baton.note_avoid("p1", "m1", duration_ms=50)
        self.assertTrue(baton.has_model_avoid())
        baton._avoid_until["p1/m1"] = int(time.time() * 1000) - 1000
        self.assertFalse(baton.has_model_avoid())
        self.assertEqual(baton._avoid_until, {})


class UnavailableSwitchTest(unittest.TestCase):
    """送信前の事前切り替えと代替候補の除外。"""

    def setUp(self):
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._avoid_until = {}
        baton._auth_avoid_until = {}
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(baton.AUTO_RETURN.clear)

    def _oc(self, current, models):
        state = {"current": dict(current), "switches": [], "calls": []}

        def fake(method, path, body=None, timeout=120):
            state["calls"].append((method, path))
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(state["current"])}}
            if path == "/api/session/ses_1/model":
                model = (body or {}).get("model") or {}
                state["switches"].append(model)
                state["current"] = dict(model)
                return {"data": {}}
            if path == "/api/model":
                return {"data": [dict(m) for m in models]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake
        return state

    def test_ignores_when_no_model_avoid(self):
        baton.oc_request = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("should not call OpenCode"))
        self.assertIsNone(baton.switch_if_unavailable("ses_1"))

    def test_fallback_skips_unavailable_model(self):
        self._oc({}, [{"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
                      {"providerID": "xiaomi-token-plan-sgp", "id": "other"},
                      {"providerID": "opencode-go", "id": "muse-spark"}])
        baton.note_unavailable_text(UNAVAILABLE)
        alt = baton.fallback_model(exclude="xiaomi-token-plan-sgp/mimo-v2.6-flash")
        self.assertEqual((alt["providerID"], alt["id"]),
                         ("xiaomi-token-plan-sgp", "other"))

    def test_switches_away_from_unavailable_model(self):
        state = self._oc(
            {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
            [{"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
             {"providerID": "opencode-go", "id": "muse-spark"}])
        baton.note_unavailable_text(UNAVAILABLE)
        out = baton.switch_if_unavailable("ses_1")
        self.assertEqual(out["from"], "xiaomi-token-plan-sgp/mimo-v2.6-flash")
        self.assertEqual(out["to"], "opencode-go/muse-spark")
        self.assertEqual(out["reason"], "unavailable")
        self.assertEqual(out["retryAt"], 0)
        self.assertEqual(state["switches"], [{"providerID": "opencode-go",
                                              "id": "muse-spark"}])
        self.assertEqual(baton.AUTO_RETURN, {})


class UnavailableAsyncResendTest(unittest.TestCase):
    """実行中に現れた利用不可でも、別モデルへ替えて自動で送り直す。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton._auth_avoid_until = {}
        baton.AUTO_RETURN.clear()
        baton.ASYNC_WATCH.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def _oc(self, newest, current=None, models=None):
        state = {
            "current": current or {"providerID": "xiaomi-token-plan-sgp",
                                   "id": "mimo-v2.6-flash"},
            "models": models if models is not None else [
                {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
                {"providerID": "opencode-go", "id": "muse-spark"},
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

    def test_resends_on_async_unavailable_error(self):
        branch = self._oc(unavailable_message(with_model=False))
        baton.watch_async_failure("ses_1", {"text": "hi", "id": "msg_1",
                                            "delivery": "queue"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(baton.async_watch_tick(now_ms=watch_at + 6000), 1)
        self.assertEqual(len(branch["prompts"]), 1)
        sent = branch["prompts"][0]
        self.assertEqual(sent["text"], "hi")
        meta = sent["metadata"]["autoResend"]
        self.assertEqual(meta["from"], "xiaomi-token-plan-sgp/mimo-v2.6-flash")
        self.assertEqual(meta["to"], "opencode-go/muse-spark")
        self.assertEqual(meta["reason"], "unavailable")
        self.assertEqual(branch["switches"],
                         [{"providerID": "opencode-go", "id": "muse-spark"}])
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertFalse(baton.limits_active())
        self.assertEqual(baton.AUTO_RETURN, {})
        self.assertEqual(baton.ASYNC_WATCH["ses_1"]["attempts"], 1)


class UnavailableLiveRetryTest(unittest.TestCase):
    """送信時に Model unavailable が返ったときも、替えて1回だけ再送する。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_deprecated = dict(baton._deprecated_models)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton._auth_avoid_until = {}
        baton._deprecated_models = {}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton.AUTO_RETURN.clear()
        baton.ASYNC_WATCH.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig_deprecated)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def _fake(self, current, fail_second=False):
        attempts = []

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/experimental/usage/limits":
                return {}
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(current)}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            if path == "/api/model":
                return {"data": [
                    {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
                    {"providerID": "opencode-go", "id": "muse-spark"},
                ]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                current.update((body or {}).get("model") or {})
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                if len(attempts) == 1:
                    raise baton.RelayError(
                        "OpenCode POST /api/session/ses_1/prompt が 400 を返しました: "
                        + UNAVAILABLE, 400)
                if fail_second:
                    raise baton.RelayError("boom", 503)
                return {"data": {"id": "msg_1"}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        return attempts

    def test_prompt_retries_once_on_unavailable(self):
        current = {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"}
        attempts = self._fake(current)
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(out["modelSwitched"]["reason"], "unavailable")
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/muse-spark")
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertFalse(baton.limits_active())
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_retry_failure_restores_the_model(self):
        current = {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"}
        attempts = self._fake(current, fail_second=True)
        with self.assertRaises(baton.RelayError):
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertEqual(current["id"], "mimo-v2.6-flash")
        self.assertEqual(current["providerID"], "xiaomi-token-plan-sgp")


if __name__ == "__main__":
    unittest.main()
