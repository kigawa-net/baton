import importlib.machinery
import importlib.util
import json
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

AUTH_TEXT = "This API key has expired. Create a new API key in your dashboard."


def auth_message(provider="opencode", model="muse-ember-1.1-free",
                 with_model=True, kind="assistant"):
    message = {"type": kind, "id": "msg_err",
               "error": {"type": "provider.auth", "message": AUTH_TEXT},
               "time": {"created": int(time.time() * 1000)}}
    if with_model:
        message["model"] = {"providerID": provider, "id": model}
    return message


class AuthDetectTest(unittest.TestCase):
    """認証エラー文面の検知とプロバイダ単位の回避記録。"""

    def setUp(self):
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_state = dict(baton._limit_state)
        baton._auth_avoid_until = {}
        baton._avoid_until = {}
        baton._limit_state = {"providers": {}, "models": {}}
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def test_looks_like_auth_error(self):
        self.assertTrue(baton.looks_like_auth_error(AUTH_TEXT))
        self.assertTrue(baton.looks_like_auth_error("boom", "provider.auth"))
        self.assertTrue(baton.looks_like_auth_error("Invalid API Key"))

    def test_avoid_until_combines_auth_and_model_avoids(self):
        now = int(time.time() * 1000)
        baton._auth_avoid_until["p1"] = now + 60_000
        baton._avoid_until["p1/m1"] = now + 30_000
        # 認証回避（プロバイダ全体）の方が優先される。
        self.assertEqual(baton.avoid_until("p1", "m1"), now + 60_000)
        self.assertEqual(baton.avoid_until("p1"), now + 60_000)
        # モデル回避だけなら、そのモデルだけが対象。
        baton._auth_avoid_until = {}
        baton._avoid_until = {"p1/m1": now + 30_000}
        self.assertEqual(baton.avoid_until("p1", "m1"), now + 30_000)
        self.assertEqual(baton.avoid_until("p1"), 0)
        self.assertEqual(baton.avoid_until("p1", "m2"), 0)
        # 期限切れは捨てて 0。
        baton._avoid_until = {"p1/m1": now - 1000}
        self.assertEqual(baton.avoid_until("p1", "m1"), 0)
        self.assertEqual(baton._avoid_until, {})
        self.assertTrue(baton.looks_like_auth_error("[401] Unauthorized"))
        self.assertTrue(baton.looks_like_auth_error("Authentication required"))
        self.assertFalse(baton.looks_like_auth_error("quota exhausted", "provider.quota"))
        self.assertFalse(baton.looks_like_auth_error("Provider blocked the response"))
        self.assertFalse(baton.looks_like_auth_error("usage limit reached"))
        self.assertFalse(baton.looks_like_auth_error(None))
        self.assertFalse(baton.looks_like_auth_error("boom", "provider.error"))

    def test_note_auth_error_avoids_whole_provider(self):
        self.assertTrue(baton.note_auth_error(auth_message()))
        self.assertTrue(baton.is_avoided("opencode", "muse-ember-1.1-free"))
        self.assertTrue(baton.is_avoided("opencode", "deepseek-v4.1-flash-free"))
        # モデル未指定でもプロバイダ単位で回避中と判定する。
        self.assertTrue(baton.is_avoided("opencode"))
        self.assertFalse(baton.is_avoided("opencode-go", "muse-spark"))
        self.assertTrue(baton.has_auth_avoid())

    def test_note_limit_error_records_auth_too(self):
        # 会話の履歴走査（note_limit_error）からも記録できる。
        self.assertTrue(baton.note_limit_error(auth_message()))
        self.assertTrue(baton.is_avoided("opencode", "anything"))
        # 制限としては記録しない（上限表示に出ない）。
        self.assertFalse(baton.limits_active())
        self.assertFalse(baton.is_model_limited("opencode", "muse-ember-1.1-free"))

    def test_note_auth_error_without_provider_does_not_record(self):
        self.assertTrue(baton.note_auth_error(auth_message(with_model=False)))
        self.assertFalse(baton.has_auth_avoid())
        self.assertFalse(baton.is_avoided("opencode", "x"))

    def test_expiry_purges_auth_avoid(self):
        baton.note_auth_provider("opencode", duration_ms=50)
        self.assertTrue(baton.is_avoided("opencode", "m1"))
        baton._auth_avoid_until["opencode"] = int(time.time() * 1000) - 1000
        self.assertFalse(baton.is_avoided("opencode", "m1"))
        self.assertNotIn("opencode", baton._auth_avoid_until)
        baton._auth_avoid_until["opencode"] = int(time.time() * 1000) - 1000
        self.assertFalse(baton.has_auth_avoid())
        self.assertEqual(baton._auth_avoid_until, {})

    def test_clear_auth_avoid(self):
        baton.note_auth_provider("opencode")
        baton.note_auth_provider("p2")
        self.assertTrue(baton.clear_auth_avoid("opencode"))
        self.assertFalse(baton.is_avoided("opencode", "m1"))
        self.assertTrue(baton.is_avoided("p2", "m1"))
        self.assertTrue(baton.clear_auth_avoid())
        self.assertFalse(baton.has_auth_avoid())
        self.assertFalse(baton.clear_auth_avoid("opencode"))
        baton.note_auth_provider("")
        self.assertFalse(baton.has_auth_avoid())

    def test_stale_observed_does_not_record(self):
        # 古い失敗文面（履歴の再スキャン）では今の回避を記録しない。
        stale = int(time.time() * 1000) - (baton.LIMIT_MESSAGE_STALE_MS + 60_000)
        baton.note_auth_provider("opencode", observed_ms=stale)
        self.assertFalse(baton.has_auth_avoid())
        self.assertFalse(baton.is_avoided("opencode"))

    def test_recent_observed_records_from_observed_time(self):
        # 期限は観測時刻起点（now 起点にしない）。
        observed = int(time.time() * 1000) - 60_000
        baton.note_auth_provider("opencode", observed_ms=observed)
        self.assertTrue(baton.is_avoided("opencode"))
        self.assertLessEqual(baton._auth_avoid_until["opencode"],
                             observed + baton.AVOID_AUTH_MS + 1000)

    def test_rereading_same_text_does_not_extend(self):
        observed = int(time.time() * 1000) - 60_000
        baton.note_auth_provider("opencode", observed_ms=observed)
        first = baton._auth_avoid_until["opencode"]
        # 同じ失敗文面の再読（resend_after_auth の二重記録など）で
        # 期限が延びない。
        baton.note_auth_provider("opencode", observed_ms=observed)
        self.assertEqual(baton._auth_avoid_until["opencode"], first)

    def test_live_failure_always_records(self):
        # observed_ms 無しの live の失敗は常に記録する。
        baton.note_auth_provider("opencode")
        self.assertTrue(baton.has_auth_avoid())

    def test_note_auth_error_uses_message_time(self):
        # 認証エラーのメッセージでも、古ければ記録しない（検知は True）。
        stale = auth_message()
        stale["time"] = {"created": int(time.time() * 1000)
                         - (baton.LIMIT_MESSAGE_STALE_MS + 60_000)}
        self.assertTrue(baton.note_auth_error(stale))
        self.assertFalse(baton.has_auth_avoid())
        # 新しいメッセージは記録する。
        self.assertTrue(baton.note_auth_error(auth_message()))
        self.assertTrue(baton.has_auth_avoid())

    def test_record_log_names_caller(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            baton.note_auth_provider("opencode")
        out = buf.getvalue()
        self.assertIn("baton auth-avoid: provider=opencode", out)
        # 呼び出し元はテストメソッド（note_auth_error は中継なので飛ばす）。
        self.assertIn("from=test_record_log_names_caller", out)
        # note_auth_error 経由でも、記録したときに呼び出し元が出る。
        baton._auth_avoid_until = {}
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            baton.note_auth_error(auth_message())
        self.assertIn("from=test_record_log_names_caller", buf.getvalue())


class AuthFallbackTest(unittest.TestCase):
    """回避中のプロバイダのモデルは代替候補から外れる。"""

    def setUp(self):
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._auth_avoid_until = {}
        baton._avoid_until = {}
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def _oc(self, models):
        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [dict(m) for m in models]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake

    def test_fallback_model_skips_auth_avoided_provider(self):
        self._oc([{"providerID": "opencode", "id": "muse-ember-1.1-free"},
                  {"providerID": "opencode", "id": "deepseek-v4.1-flash-free"},
                  {"providerID": "opencode-go", "id": "muse-spark"}])
        baton.note_auth_provider("opencode")
        alt = baton.fallback_model(exclude="opencode/muse-ember-1.1-free")
        self.assertEqual((alt["providerID"], alt["id"]),
                         ("opencode-go", "muse-spark"))
        self.assertIsNone(baton.cheapest_usable_model("opencode"))

    def test_save_and_load_persist_auth_avoid(self):
        orig_persist = baton.ROUTING_PERSIST
        orig_routing = baton.ROUTING_FILE
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.ROUTING_PERSIST = True
        baton.ROUTING_FILE = Path(tmp.name) / "routing.json"
        self.addCleanup(setattr, baton, "ROUTING_PERSIST", orig_persist)
        self.addCleanup(setattr, baton, "ROUTING_FILE", orig_routing)
        baton.note_auth_provider("opencode")
        data = json.loads(baton.ROUTING_FILE.read_text(encoding="utf-8"))
        self.assertIn("opencode", data["auth_avoid"])
        # メモリを消して読み直すと戻る。
        baton._auth_avoid_until = {}
        baton.load_routing_state()
        self.assertTrue(baton.is_avoided("opencode", "m1"))
        # 期限切れは読み込まない。
        past = int(time.time() * 1000) - 1000
        baton.ROUTING_FILE.write_text(json.dumps({
            "providers": {}, "models": {},
            "auth_avoid": {"opencode": past},
        }), encoding="utf-8")
        baton._auth_avoid_until = {}
        baton.load_routing_state()
        self.assertFalse(baton.is_avoided("opencode", "m1"))


class AuthSwitchTest(unittest.TestCase):
    """送信前の事前切り替え（回避中のプロバイダから別プロバイダへ）。"""

    def setUp(self):
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._auth_avoid_until = {}
        baton._avoid_until = {}
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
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

    def test_ignores_when_no_auth_avoid(self):
        baton.oc_request = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("should not call OpenCode"))
        self.assertIsNone(baton.switch_if_auth("ses_1"))

    def test_switches_away_from_auth_avoided_provider(self):
        state = self._oc(
            {"providerID": "opencode", "id": "muse-ember-1.1-free"},
            [{"providerID": "opencode", "id": "muse-ember-1.1-free"},
             {"providerID": "opencode", "id": "deepseek-v4.1-flash-free"},
             {"providerID": "opencode-go", "id": "muse-spark"}])
        baton.note_auth_provider("opencode")
        out = baton.switch_if_auth("ses_1")
        self.assertEqual(out["from"], "opencode/muse-ember-1.1-free")
        self.assertEqual(out["to"], "opencode-go/muse-spark")
        self.assertEqual(out["reason"], "auth")
        self.assertEqual(out["retryAt"], 0)
        self.assertEqual(state["switches"], [{"providerID": "opencode-go",
                                              "id": "muse-spark"}])
        # 自動復帰の対象にしない（解除期限が無いため）。
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_other_provider_session_is_left_alone(self):
        state = self._oc(
            {"providerID": "opencode-go", "id": "muse-spark"},
            [{"providerID": "opencode", "id": "m1"},
             {"providerID": "opencode-go", "id": "muse-spark"}])
        baton.note_auth_provider("opencode")
        self.assertIsNone(baton.switch_if_auth("ses_1"))
        self.assertEqual(state["switches"], [])


class AuthAsyncResendTest(unittest.TestCase):
    """実行中に現れた認証エラーでも、別プロバイダへ替えて自動で送り直す。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        baton._auth_avoid_until = {}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        baton.ASYNC_WATCH.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def _oc(self, newest, current=None, models=None):
        state = {
            "current": current or {"providerID": "opencode",
                                   "id": "muse-ember-1.1-free"},
            "models": models if models is not None else [
                {"providerID": "opencode", "id": "muse-ember-1.1-free"},
                {"providerID": "opencode", "id": "deepseek-v4.1-flash-free"},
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

    def _tick(self, watch_at, advance_ms=6000):
        return baton.async_watch_tick(now_ms=watch_at + advance_ms)

    def test_resends_on_async_auth_error(self):
        branch = self._oc(auth_message())
        baton.watch_async_failure("ses_1", {"text": "hi", "id": "msg_1",
                                            "delivery": "queue"})
        watch_at = baton.ASYNC_WATCH["ses_1"]["at"]
        self.assertEqual(self._tick(watch_at), 1)
        self.assertEqual(len(branch["prompts"]), 1)
        sent = branch["prompts"][0]
        self.assertEqual(sent["text"], "hi")
        meta = sent["metadata"]["autoResend"]
        self.assertEqual(meta["from"], "opencode/muse-ember-1.1-free")
        self.assertEqual(meta["to"], "opencode-go/muse-spark")
        self.assertEqual(meta["reason"], "auth")
        self.assertEqual(branch["switches"],
                         [{"providerID": "opencode-go", "id": "muse-spark"}])
        # プロバイダ全体が回避され、自動復帰は登録されない。
        self.assertTrue(baton.is_avoided("opencode", "deepseek-v4.1-flash-free"))
        self.assertFalse(baton.limits_active())
        self.assertEqual(baton.AUTO_RETURN, {})
        self.assertEqual(baton.ASYNC_WATCH["ses_1"]["attempts"], 1)


class AuthLiveRetryTest(unittest.TestCase):
    """送信時に 401 が返ったときも、記録して別プロバイダへ替えて1回だけ再送する。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_auth = dict(baton._auth_avoid_until)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_deprecated = dict(baton._deprecated_models)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        baton._auth_avoid_until = {}
        baton._avoid_until = {}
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
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_deprecated_models", self.orig_deprecated)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.ASYNC_WATCH.clear)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_prompt_retries_once_on_auth_error(self):
        attempts = []
        current = {"providerID": "opencode", "id": "muse-ember-1.1-free"}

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
                    {"providerID": "opencode", "id": "muse-ember-1.1-free"},
                    {"providerID": "opencode", "id": "deepseek-v4.1-flash-free"},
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
                        "OpenCode POST /api/session/ses_1/prompt が 401 を返しました: "
                        + AUTH_TEXT, 401)
                return {"data": {"id": "msg_1"}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(out["modelSwitched"]["reason"], "auth")
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/muse-spark")
        self.assertTrue(baton.is_avoided("opencode", "any-model"))
        self.assertFalse(baton.limits_active())
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_retry_failure_restores_the_model(self):
        attempts = []
        current = {"providerID": "opencode", "id": "muse-ember-1.1-free"}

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
                    {"providerID": "opencode", "id": "muse-ember-1.1-free"},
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
                        "OpenCode POST /api/session/ses_1/prompt が 401 を返しました: "
                        + AUTH_TEXT, 401)
                raise baton.RelayError("boom", 503)
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError):
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        # 認証回避の記録は残す（次の送信の事前切り替えに使う）。
        self.assertTrue(baton.is_avoided("opencode", "muse-ember-1.1-free"))
        # モデルは替えたままにしない（勝手に替わって見える）。
        self.assertEqual(current["id"], "muse-ember-1.1-free")
        self.assertEqual(current["providerID"], "opencode")

    def test_note_model_ok_clears_auth_avoid_on_success(self):
        current = {"providerID": "opencode", "id": "muse-ember-1.1-free"}
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path))
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(current)}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        baton.note_auth_provider("opencode")
        self.handler().note_model_ok("ses_1")
        self.assertFalse(baton.is_avoided("opencode", "muse-ember-1.1-free"))
        self.assertFalse(baton.has_auth_avoid())
        self.assertIn(("GET", "/api/session/ses_1"), calls)


if __name__ == "__main__":
    unittest.main()
