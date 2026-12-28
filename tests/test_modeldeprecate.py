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
baton._deprecated_models = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

DEPRECATED = ("Model muse-spark-1.3-contributor has been deprecated. "
              "Use muse-ember-1.1 instead.")
DEPRECATED_410 = "[410] リクエストが失敗しました: " + DEPRECATED
WEEKLY = ("You've reached your weekly usage limit for your plan. "
          "Your limit resets at 2999-01-01T00:00:00.000Z. Please wait.")


def deprecation_message(provider="opencode-go",
                        failed="muse-spark-1.3-contributor",
                        with_model=True, kind="assistant"):
    message = {"type": kind, "id": "msg_err",
               "error": {"type": "provider.error", "message": DEPRECATED,
                         "status": 410},
               "time": {"created": int(time.time() * 1000)}}
    if with_model:
        message["model"] = {"providerID": provider, "id": failed}
    return message


class DeprecateStateTest(unittest.TestCase):
    """廃止（410）文面の検知と記録。上限と違い解除されないため候補から外す。"""

    def setUp(self):
        self.orig = dict(baton._deprecated_models)
        self.orig_state = dict(baton._limit_state)
        baton._deprecated_models = {}
        baton._limit_state = {"providers": {}, "models": {}}
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def test_parses_successor_from_error_text(self):
        self.assertTrue(baton.looks_like_deprecated(DEPRECATED))
        self.assertTrue(baton.looks_like_deprecated(DEPRECATED_410))
        self.assertEqual(baton.deprecated_successor_id(DEPRECATED_410),
                         "muse-ember-1.1")

    def test_unrelated_text_is_not_deprecated(self):
        self.assertFalse(baton.looks_like_deprecated("usage limit reached"))
        self.assertFalse(baton.looks_like_deprecated("connection reset"))
        self.assertIsNone(baton.deprecated_successor_id("usage limit reached"))

    def test_note_deprecated_error_records_model_and_successor(self):
        self.assertTrue(baton.note_deprecated_error(deprecation_message()))
        self.assertTrue(baton.is_model_deprecated(
            "opencode-go", "muse-spark-1.3-contributor"))
        self.assertFalse(baton.is_model_deprecated("opencode-go", "other"))
        self.assertEqual(baton._deprecated_models.get(
            "opencode-go/muse-spark-1.3-contributor"), "muse-ember-1.1")

    def test_note_limit_error_records_deprecation_too(self):
        # 会話の履歴走査（note_limit_error）からも記録できる。
        self.assertTrue(baton.note_limit_error(deprecation_message()))
        self.assertTrue(baton.is_model_deprecated(
            "opencode-go", "muse-spark-1.3-contributor"))

    def test_note_deprecated_text_reads_model_id_from_text(self):
        # メッセージに model が無くても、provider と文面が分かれば記録できる。
        self.assertTrue(baton.note_deprecated_text(DEPRECATED_410, "opencode-go"))
        self.assertTrue(baton.is_model_deprecated(
            "opencode-go", "muse-spark-1.3-contributor"))

    def test_note_deprecated_error_without_provider(self):
        self.assertFalse(baton.note_deprecated_error(
            deprecation_message(with_model=False)))
        self.assertFalse(baton.is_model_deprecated("opencode-go", "x"))

    def test_limit_errors_are_not_recorded_as_deprecation(self):
        message = {"type": "assistant", "id": "m1",
                   "model": {"providerID": "p1", "id": "m1"},
                   "error": {"type": "provider.quota", "message": WEEKLY,
                             "status": 429},
                   "time": {"created": int(time.time() * 1000)}}
        self.assertFalse(baton.note_deprecated_error(message))
        # 上限系は従来どおり制限として記録される（note_limit_error から）。
        self.assertTrue(baton.note_limit_error(message))
        self.assertTrue(baton.is_model_limited("p1", "m1"))
        self.assertFalse(baton.is_model_deprecated("p1", "m1"))

    def test_error_hint_mentions_deprecation(self):
        retryable, hint = baton.error_hint(DEPRECATED, 410)
        self.assertFalse(retryable)
        self.assertIn("廃止", hint)

    def test_error_entry_carries_the_hint(self):
        entry = baton.error_entry(deprecation_message())
        self.assertIsNotNone(entry)
        self.assertIn("410", entry["text"])
        self.assertIn("廃止", entry["hint"])


class ModelsTest(unittest.TestCase):
    """廃止を記録したモデルは一覧と代替候補から外れる。"""

    def setUp(self):
        self.orig = dict(baton._deprecated_models)
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._deprecated_models = {}
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_limit_cache", {"at": 0.0, "limits": None})
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(baton.AUTO_RETURN.clear)

    def _oc(self, models):
        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [dict(m) for m in models]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake

    def test_list_models_skips_deprecated(self):
        self._oc([{"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                  {"providerID": "opencode-go", "id": "muse-ember-1.1"}])
        baton.note_deprecated_model("opencode-go", "muse-spark-1.3-contributor",
                                    "muse-ember-1.1")
        out = baton.list_models()["models"]
        self.assertEqual([m["id"] for m in out], ["muse-ember-1.1"])

    def test_fallback_model_skips_deprecated(self):
        self._oc([{"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                  {"providerID": "p2", "id": "b"}])
        baton.note_deprecated_model("opencode-go", "muse-spark-1.3-contributor")
        alt = baton.fallback_model(exclude="opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(alt["id"], "b")

    def test_resolve_successor_prefers_same_provider(self):
        self._oc([{"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                  {"providerID": "opencode-go", "id": "muse-ember-1.1"},
                  {"providerID": "p2", "id": "muse-ember-1.1"}])
        alt = baton.resolve_successor_model("muse-ember-1.1", "opencode-go",
                                            exclude_key="opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(alt["providerID"], "opencode-go")
        self.assertEqual(alt["id"], "muse-ember-1.1")

    def test_resolve_successor_skips_limited_same_provider(self):
        self._oc([{"providerID": "opencode-go", "id": "muse-ember-1.1"},
                  {"providerID": "p2", "id": "muse-ember-1.1"}])
        baton._limit_state["models"]["opencode-go/muse-ember-1.1"] = 9_999_999_999_999
        alt = baton.resolve_successor_model("muse-ember-1.1", "opencode-go")
        self.assertEqual(alt["providerID"], "p2")

    def test_resolve_successor_missing(self):
        self._oc([{"providerID": "opencode-go", "id": "a"}])
        self.assertIsNone(baton.resolve_successor_model("muse-ember-1.1",
                                                        "opencode-go"))


class SwitchTest(unittest.TestCase):
    """送信前の事前切り替え。推奨先（Use Y instead）を優先する。"""

    def setUp(self):
        self.orig = dict(baton._deprecated_models)
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._deprecated_models = {}
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_limit_cache", {"at": 0.0, "limits": None})
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(baton.AUTO_RETURN.clear)

    def _oc(self, current, models, switches=None):
        state = {"current": dict(current), "switches": switches or []}

        def fake(method, path, body=None, timeout=120):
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

    def test_ignores_healthy_model(self):
        baton.oc_request = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("should not call OpenCode"))
        self.assertIsNone(baton.switch_if_deprecated("ses_1"))

    def test_switches_to_recorded_successor(self):
        state = self._oc({"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                         [{"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                          {"providerID": "opencode-go", "id": "muse-ember-1.1"}])
        baton.note_deprecated_model("opencode-go", "muse-spark-1.3-contributor",
                                    "muse-ember-1.1")
        out = baton.switch_if_deprecated("ses_1")
        self.assertEqual(out["from"], "opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(out["to"], "opencode-go/muse-ember-1.1")
        self.assertEqual(out["reason"], "deprecated")
        self.assertEqual(out["retryAt"], 0)
        self.assertEqual(state["switches"], [{"providerID": "opencode-go",
                                              "id": "muse-ember-1.1"}])
        # 廃止は解除されないため、自動復帰は記録しない。
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_switches_to_candidate_without_successor(self):
        state = self._oc({"providerID": "opencode-go", "id": "dead"},
                         [{"providerID": "opencode-go", "id": "dead"},
                          {"providerID": "p2", "id": "b"}])
        baton.note_deprecated_model("opencode-go", "dead")
        out = baton.switch_if_deprecated("ses_1")
        self.assertEqual(out["to"], "p2/b")
        self.assertEqual(state["switches"], [{"providerID": "p2", "id": "b"}])

    def test_no_candidate_keeps_the_model(self):
        self._oc({"providerID": "opencode-go", "id": "dead"},
                 [{"providerID": "opencode-go", "id": "dead"}])
        baton.note_deprecated_model("opencode-go", "dead")
        self.assertIsNone(baton.switch_if_deprecated("ses_1"))


class AutoResendTest(unittest.TestCase):
    """実行中に現れた廃止エラー（410）でも、上限と同じく自動で送り直す。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        self.orig_deprecated = dict(baton._deprecated_models)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        baton._deprecated_models = {}
        baton.AUTO_RETURN.clear()
        baton.ASYNC_WATCH.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig_deprecated)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def _oc(self, newest, current=None, models=None):
        state = {
            "current": current or {"providerID": "opencode-go",
                                   "id": "muse-spark-1.3-contributor"},
            "models": models if models is not None else [
                {"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                {"providerID": "opencode-go", "id": "muse-ember-1.1"},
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

    def _tick(self, watch_at, advance_ms=6000):
        return baton.async_watch_tick(now_ms=watch_at + advance_ms)

    def test_resends_on_async_deprecation_error(self):
        branch = self._oc(deprecation_message())
        baton.watch_async_failure("ses_1", {"text": "hi", "id": "msg_1",
                                            "delivery": "queue"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 1)
        self.assertEqual(len(branch["prompts"]), 1)
        sent = branch["prompts"][0]
        self.assertEqual(sent["text"], "hi")
        meta = sent["metadata"]["autoResend"]
        self.assertEqual(meta["from"], "opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(meta["to"], "opencode-go/muse-ember-1.1")
        self.assertEqual(meta["reason"], "deprecated")
        self.assertEqual(branch["switches"],
                         [{"providerID": "opencode-go", "id": "muse-ember-1.1"}])
        # 廃止は記録され、自動復帰は登録されない（解除されないため）。
        self.assertTrue(baton.is_model_deprecated(
            "opencode-go", "muse-spark-1.3-contributor"))
        self.assertEqual(baton.AUTO_RETURN, {})
        self.assertEqual(baton.ASYNC_WATCH["ses_1"]["attempts"], 1)

    def test_limit_errors_keep_the_limit_path(self):
        monthly = ("OpenCode Go monthly usage limit reached. Switch to a free "
                   "model, or turn on Extra Usage.")
        newest = {"type": "assistant", "id": "msg_err",
                  "model": {"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                  "error": {"type": "provider.go-limit", "message": monthly},
                  "time": {"created": int(time.time() * 1000)}}
        branch = self._oc(newest)
        baton.watch_async_failure("ses_1", {"text": "hi"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 1)
        meta = branch["prompts"][0]["metadata"]["autoResend"]
        self.assertNotEqual(meta.get("reason"), "deprecated")


class LiveRetryTest(unittest.TestCase):
    """送信時に 410 が返ったときも、記録して代替へ替えて1回だけ再送する。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_deprecated = dict(baton._deprecated_models)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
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
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig_deprecated)
        self.addCleanup(setattr, baton, "_limit_cache", {"at": 0.0, "limits": None})
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_prompt_retries_once_on_deprecation(self):
        attempts = []
        current = {"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"}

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
                return {"data": [{"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                                 {"providerID": "opencode-go", "id": "muse-ember-1.1"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                current.update((body or {}).get("model") or {})
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                if len(attempts) == 1:
                    raise baton.RelayError(
                        "OpenCode POST /api/session/ses_1/prompt が 410 を返しました: "
                        + DEPRECATED, 410)
                return {"data": {"id": "msg_1"}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(out["modelSwitched"]["reason"], "deprecated")
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/muse-ember-1.1")
        self.assertTrue(baton.is_model_deprecated(
            "opencode-go", "muse-spark-1.3-contributor"))
        # 廃止は解除されないため、自動復帰は記録しない。
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_retry_failure_restores_the_model(self):
        attempts = []
        current = {"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"}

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
                return {"data": [{"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
                                 {"providerID": "opencode-go", "id": "muse-ember-1.1"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                current.update((body or {}).get("model") or {})
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                raise baton.RelayError(
                    "OpenCode POST /api/session/ses_1/prompt が 410 を返しました: "
                    + DEPRECATED, 410)
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError):
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        # 廃止の記録は残す（次の送信の事前切り替えに使う）。
        self.assertTrue(baton.is_model_deprecated(
            "opencode-go", "muse-spark-1.3-contributor"))
        # モデルは替えたままにしない（勝手に替わって見える）。
        self.assertEqual(current["id"], "muse-spark-1.3-contributor")


if __name__ == "__main__":
    unittest.main()
