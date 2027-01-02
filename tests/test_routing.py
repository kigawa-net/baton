import importlib.machinery
import importlib.util
import datetime
import json
import re
import shutil
import subprocess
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
# import 時の load_routing_state() が、baton を動かしている環境の実記録
# （廃止モデルなど。pod や dev では routing.json が実在する）を読むことが
# ある。テストは空の状態から始める。
baton._deprecated_models.clear()
baton._auth_avoid_until.clear()
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

FAR = 9_999_999_999_999


class LimitDeadlineTest(unittest.TestCase):
    def setUp(self):
        self.orig = dict(baton._limit_state)
        baton._limit_state = {"providers": {}, "models": {}}

    def tearDown(self):
        baton._limit_state = self.orig

    def test_free_model_has_no_deadline(self):
        self.assertEqual(baton.limit_until("p1", "m1"), 0)
        self.assertEqual(baton.earliest_limit_reset(), 0)
        self.assertEqual(baton.format_until(0), "")

    def test_provider_deadline_applies_to_its_models(self):
        baton._limit_state["providers"]["p1"] = FAR
        self.assertTrue(baton.is_model_limited("p1", "m1"))
        self.assertEqual(baton.limit_until("p1", "m1"), FAR)
        self.assertEqual(baton.limit_until("p1"), FAR)
        self.assertEqual(baton.earliest_limit_reset(), FAR)

    def test_model_deadline_prefers_model_entry(self):
        baton._limit_state["providers"]["p1"] = FAR
        baton._limit_state["models"]["p1/m1"] = FAR - 1000
        self.assertEqual(baton.limit_until("p1", "m1"), FAR - 1000)
        self.assertEqual(baton.limit_until("p1", "other"), FAR)
        self.assertEqual(baton.earliest_limit_reset(), FAR - 1000)

    def test_earliest_reset_picks_minimum(self):
        baton._limit_state["providers"]["p1"] = FAR
        baton._limit_state["models"]["p2/m2"] = FAR - 5000
        self.assertEqual(baton.earliest_limit_reset(), FAR - 5000)

    def test_expired_entries_have_no_deadline(self):
        baton._limit_state["providers"]["p1"] = 1
        self.assertEqual(baton.limit_until("p1"), 0)
        self.assertEqual(baton.earliest_limit_reset(), 0)

    def test_format_until_is_readable(self):
        future = int(time.time() * 1000) + 3_600_000
        text = baton.format_until(future)
        self.assertRegex(text, r"^\d{1,2}/\d{1,2} \d{2}:\d{2}$")


class LimitedUntilFieldTest(unittest.TestCase):
    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def test_list_models_carries_deadline(self):
        baton._limit_state["providers"]["p1"] = FAR

        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"},
                                 {"providerID": "p2", "id": "m2"}]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = baton.list_models()["models"]
        self.assertEqual(out[0]["limitedUntil"], FAR)
        self.assertNotIn("limitedUntil", out[1])

    def test_session_model_carries_deadline(self):
        baton._limit_state["models"]["p1/m1"] = FAR - 10
        baton.oc_request = lambda *a, **k: {"data": {
            "id": "ses_1", "model": {"providerID": "p1", "id": "m1"}}}
        out = baton.session_model("ses_1")
        self.assertEqual(out["model"]["limitedUntil"], FAR - 10)


class NoFallbackDeadlineTest(unittest.TestCase):
    def setUp(self):
        self.orig_oc = baton.oc_request
        self.orig_state = dict(baton._limit_state)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        self.orig_cache = dict(baton._limit_cache)
        baton._limit_cache = {"at": 0.0, "limits": None}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_no_fallback_error_names_earliest_reset(self):
        baton._limit_state["models"]["p1/m1"] = FAR

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                raise baton.RelayError("OpenCode POST が 429 を返しました: usage limit", 429)
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError) as ctx:
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        # 切り替え先が無いときは、最も早い解除期限を添える。
        self.assertIn("解除", str(ctx.exception))


class AutoReturnTest(unittest.TestCase):
    """解除期限が来たら、自動的に逃がした元のモデルに戻す。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        self.orig_checked = baton._limit_checked_at
        baton._limit_state = {"providers": {}, "models": {}}
        self.orig_cache = dict(baton._limit_cache)
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton._limit_checked_at = time.time()  # refresh をスキップ
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_limit_checked_at", self.orig_checked)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)

    def patch(self, models, current, allow=None, prompt_ok=True):
        """OpenCode をフェイクし、モデルの現在値を self.current で追跡する。"""
        self.current = list(current)
        self.calls = []
        if allow is not None:
            baton.MODELS_FILE.write_text(json.dumps({"allow": allow}),
                                         encoding="utf-8")

        def fake(method, path, body=None, timeout=120):
            self.calls.append((method, path, body))
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": self.current[0],
                                           "id": self.current[1]}}}
            if path == "/api/session/ses_1/model":
                self.current[:] = [body["model"]["providerID"], body["model"]["id"]]
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                if not prompt_ok:
                    raise baton.RelayError("OpenCode POST が 429 を返しました: usage limit", 429)
                return {"data": {"id": "msg_1"}}
            if path == "/api/model":
                return {"data": models}
            if path == "/api/config":
                return []
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def entry(self, from_key, to_key, until, at=None):
        baton.AUTO_RETURN["ses_1"] = {"from": from_key, "to": to_key,
                                      "until": until,
                                      "at": at if at is not None else time.time()}

    def test_switch_records_and_returns_after_deadline(self):
        baton._limit_state["providers"]["opencode-go"] = FAR
        self.patch([{"providerID": "opencode-go", "id": "a"},
                    {"providerID": "p2", "id": "b"}], ["opencode-go", "a"])
        out = baton.switch_if_limited("ses_1")
        self.assertEqual(out["to"], "p2/b")
        self.assertEqual(self.current, ["p2", "b"])
        entry = baton.AUTO_RETURN["ses_1"]
        self.assertEqual(entry["from"], "opencode-go/a")
        self.assertEqual(entry["until"], FAR)
        # 期限が来ていないので戻さない。ここで API を呼ぶと送信ごとに
        # 遅延になるので、呼び出し回数も増やさない。
        calls_before = len(self.calls)
        self.assertIsNone(baton.maybe_return_model("ses_1"))
        self.assertEqual(len(self.calls), calls_before)
        self.assertEqual(self.current, ["p2", "b"])
        # 解除された（制限記録を消す）＋期限到来。
        baton._limit_state["providers"] = {}
        entry["until"] = int(time.time() * 1000) - 1000
        out = baton.maybe_return_model("ses_1")
        self.assertEqual(out["reason"], "restored")
        self.assertEqual(out["to"], "opencode-go/a")
        self.assertEqual(self.current, ["opencode-go", "a"])
        self.assertNotIn("ses_1", baton.AUTO_RETURN)

    def test_manual_change_drops_entry(self):
        self.entry("opencode-go/a", "p2/b", 1)
        self.patch([{"providerID": "p3", "id": "z"}], ["p3", "z"])
        self.assertIsNone(baton.maybe_return_model("ses_1"))
        self.assertNotIn("ses_1", baton.AUTO_RETURN)
        self.assertEqual(self.current, ["p3", "z"])  # 触らない

    def test_still_limited_keeps_entry(self):
        self.entry("opencode-go/a", "p2/b", 1)
        baton._limit_state["providers"]["opencode-go"] = FAR
        self.patch([{"providerID": "p2", "id": "b"}], ["p2", "b"])
        self.assertIsNone(baton.maybe_return_model("ses_1"))
        self.assertIn("ses_1", baton.AUTO_RETURN)  # 次回見直す
        self.assertEqual(self.current, ["p2", "b"])

    def test_removed_from_allowlist_drops_entry(self):
        self.entry("opencode-go/a", "p2/b", 1)
        self.patch([{"providerID": "opencode-go", "id": "a"},
                    {"providerID": "p2", "id": "b"}], ["p2", "b"],
                   allow=["p2/b"])
        self.assertIsNone(baton.maybe_return_model("ses_1"))
        self.assertNotIn("ses_1", baton.AUTO_RETURN)
        self.assertEqual(self.current, ["p2", "b"])

    def test_no_record_without_deadline(self):
        # 解除時刻が読めないときは戻さない（勝手に触らない）。
        baton.note_auto_return("ses_1", "p9/m", "p2/b")
        self.assertNotIn("ses_1", baton.AUTO_RETURN)

    def test_long_limit_entry_survives_past_seven_days(self):
        # 月次の上限（20日後）のように解除期限が7日より先でも、
        # 記録から7日で捨てない（解除後に元のモデルへ戻すため）。
        now = time.time()
        until_ms = int((now + 20 * 86400) * 1000)
        self.assertFalse(baton._auto_return_stale(
            {"at": now - 8 * 86400, "until": until_ms}, now))
        # 解除期限＋猶予を過ぎたら捨てる。
        past_until = int((now - 8 * 86400) * 1000)
        self.assertTrue(baton._auto_return_stale(
            {"at": now - 16 * 86400, "until": past_until}, now))
        # 解除期限がまだ先なら、記録が古くても解除までは残す。
        self.assertFalse(baton._auto_return_stale(
            {"at": now - 8 * 86400, "until": int((now + 3600) * 1000)}, now))
        # 記録から7日以内なら残す。
        self.assertFalse(baton._auto_return_stale(
            {"at": now - 3 * 86400, "until": int((now + 3600) * 1000)}, now))

    def test_note_auto_return_keeps_long_limit_record(self):
        # 再記録時の掃除で、解除期限が7日より先の記録を落とさない。
        now = time.time()
        long_until = int((now + 20 * 86400) * 1000)
        baton.AUTO_RETURN["ses_old"] = {
            "from": "p1/a", "to": "p2/b", "until": long_until,
            "at": now - 8 * 86400}
        baton.AUTO_RETURN["ses_dead"] = {
            "from": "p1/a", "to": "p2/b",
            "until": int((now - 8 * 86400) * 1000), "at": now - 16 * 86400}
        baton._limit_state["providers"]["opencode-go"] = long_until
        baton.note_auto_return("ses_new", "opencode-go/a", "p2/b")
        self.assertIn("ses_old", baton.AUTO_RETURN)
        self.assertNotIn("ses_dead", baton.AUTO_RETURN)
        self.assertIn("ses_new", baton.AUTO_RETURN)

    def test_chained_switch_keeps_original(self):
        self.entry("opencode-go/a", "p2/b", FAR)
        baton.note_auto_return("ses_1", "p2/b", "p3/c")
        entry = baton.AUTO_RETURN["ses_1"]
        # 元のモデルとその解除期限を維持し、行き先だけ差し替える。
        self.assertEqual(entry["from"], "opencode-go/a")
        self.assertEqual(entry["to"], "p3/c")
        self.assertEqual(entry["until"], FAR)

    def test_prompt_returns_model_when_deadline_passed(self):
        self.entry("opencode-go/a", "p2/b", int(time.time() * 1000) - 1000)
        self.patch([{"providerID": "opencode-go", "id": "a"},
                    {"providerID": "p2", "id": "b"}], ["p2", "b"])
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(out["modelSwitched"]["reason"], "restored")
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/a")
        self.assertEqual(self.current, ["opencode-go", "a"])
        self.assertEqual(out["itemID"], "msg_1")
        self.assertNotIn("ses_1", baton.AUTO_RETURN)

    def test_create_session_records_return(self):
        # 作成時に既定モデルが上限中で避けていたなら、解除後に戻せる。
        baton._limit_state["providers"]["opencode-go"] = FAR
        self.patch([{"providerID": "opencode-go", "id": "a"},
                    {"providerID": "p2", "id": "b"}], ["opencode-go", "a"])
        orig_cfg = baton.load_config
        bodies = []

        def fake_post(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [{"providerID": "opencode-go", "id": "a"},
                                 {"providerID": "p2", "id": "b"}]}
            if path == "/api/config":
                return []
            if path == "/api/session":
                bodies.append(body)
                return {"data": {"id": "ses_new"}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake_post
        try:
            baton.load_config = lambda: {"default_model": "opencode-go/a"}
            with tempfile.TemporaryDirectory() as tmp:
                out = baton.create_session(tmp, "T", None, None)
        finally:
            baton.load_config = orig_cfg
        self.assertEqual(bodies[0]["model"], {"providerID": "p2", "id": "b"})
        entry = baton.AUTO_RETURN[out["id"]]
        self.assertEqual(entry["from"], "opencode-go/a")
        self.assertEqual(entry["to"], "p2/b")
        self.assertEqual(entry["until"], FAR)


class QuotaExhaustedTest(unittest.TestCase):
    """"quota exhausted" は "quota exceeded" と同じく利用上限として扱う。

    OpenCode は枯渇を quota exhausted と言うことがあり、旧マーカーの
    quota exceeded だけでは見逃して切り替えも再送もされなかった。
    """

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        baton._limit_state = {"providers": {}, "models": {}}
        self.orig_cache = dict(baton._limit_cache)
        baton._limit_cache = {"at": 0.0, "limits": None}
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)

    def test_looks_like_limit(self):
        self.assertTrue(baton.looks_like_limit("AI.Error: quota exhausted"))
        self.assertTrue(baton.looks_like_limit("OpenCode POST が 429 を返しました: quota exhausted"))

    def test_records_provider_limit_without_etype(self):
        # 送信失敗の RelayError には etype が付かない。文面だけで記録する。
        self.assertTrue(baton.note_limit_text(
            "OpenCode POST /api/session/ses_1/prompt が 429 を返しました: quota exhausted",
            "xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertTrue(baton.is_model_limited("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertIn("xiaomi-token-plan-sgp", baton.limit_state()["providers"])

    def test_prompt_retries_on_quota_exhausted(self):
        attempts = []

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "xiaomi-token-plan-sgp",
                                           "id": "mimo-v2.6-flash"}}}
            if path == "/api/model":
                return {"data": [{"providerID": "xiaomi-token-plan-sgp",
                                  "id": "mimo-v2.6-flash"},
                                 {"providerID": "opencode-go",
                                  "id": "deepseek-v4.1-flash"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                if len(attempts) == 1:
                    raise baton.RelayError(
                        "OpenCode POST /api/session/ses_1/prompt が 429 を返しました: "
                        "quota exhausted", 429)
                return {"data": {"id": "msg_1"}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        out = handler.prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(out["itemID"], "msg_1")


class StaleMessageTest(unittest.TestCase):
    """古い失敗メッセージで今の制限状態を上書きしない。

    明示の解除時刻が無い記録は既定6時間の推測でしかない。履歴の走査で
    古い文面から推測を更新し続けると、終わった制限が上限中のまま残る。
    明示の将来の解除時刻があるものは古くても有効とする。
    """

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        baton._limit_state = {"providers": {}, "models": {}}
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def message(self, text, etype="provider.quota", provider="xiaomi-token-plan-sgp",
                model="mimo-v2.6-flash", age_ms=None):
        err = {"type": etype, "message": text}
        msg = {"type": "assistant", "model": {"providerID": provider, "id": model},
               "error": err}
        if age_ms is not None:
            msg["time"] = {"created": int(time.time() * 1000) - age_ms}
        return msg

    def test_stale_quota_exhausted_is_ignored(self):
        old = 15 * 3600 * 1000
        msg = self.message("quota exhausted", age_ms=old)
        self.assertFalse(baton.note_limit_error(msg))
        self.assertFalse(baton.limits_active())
        self.assertEqual(baton.limit_state(), {"providers": {}, "models": {}})

    def test_fresh_quota_exhausted_is_recorded(self):
        msg = self.message("quota exhausted", age_ms=60_000)
        self.assertTrue(baton.note_limit_error(msg))
        self.assertTrue(baton.is_model_limited("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))

    def test_old_message_with_future_reset_is_honored(self):
        old = 28 * 3600 * 1000
        # ハードコードした解除時刻は日が経つと過去になり、期限切れとして捨てられる。
        # テストの意図（古い文面でも将来の解除時刻は有効）を保つため実行時に組み立てる。
        reset = (datetime.datetime.now(datetime.timezone.utc)
                 + datetime.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        text = ("You've reached your weekly usage limit for your plan. "
                f"Your limit resets at {reset}. Please wait.")
        msg = self.message(text, provider="commandcode",
                           model="deepseek/deepseek-v4.1-flash", age_ms=old)
        self.assertTrue(baton.note_limit_error(msg))
        self.assertTrue(baton.is_model_limited("commandcode", "anything"))

    def test_stale_rate_limit_is_ignored(self):
        old = 2 * 3600 * 1000
        msg = self.message("Rate limit exceeded. Please try again later.",
                           age_ms=old)
        self.assertFalse(baton.note_limit_error(msg))
        self.assertFalse(baton.limits_active())

    def test_fresh_rate_limit_is_model_only_and_short(self):
        msg = self.message("Rate limit exceeded. Please try again later.",
                           age_ms=60_000)
        self.assertTrue(baton.note_limit_error(msg))
        state = baton.limit_state()
        self.assertNotIn("xiaomi-token-plan-sgp", state["providers"])
        until = state["models"].get("xiaomi-token-plan-sgp/mimo-v2.6-flash")
        self.assertIsNotNone(until)
        self.assertLess(until - int(time.time() * 1000), 600_000)

    def test_live_failure_without_timestamp_is_recorded(self):
        # 送信時の失敗には観測時刻が無い。常に記録する。
        self.assertTrue(baton.note_limit_text(
            "quota exhausted", "opencode-go", "deepseek-v4.1-flash"))
        self.assertTrue(baton.is_model_limited("opencode-go", "deepseek-v4.1-flash"))


class BlockEscapeTest(unittest.TestCase):
    """プロバイダのブロックでも別プロバイダへ逃がす（上限とは別枠）。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        self.orig_avoid = dict(baton._avoid_until)
        baton._limit_state = {"providers": {}, "models": {}}
        self.orig_cache = dict(baton._limit_cache)
        baton._limit_cache = {"at": 0.0, "limits": None}
        baton._avoid_until = {}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)

    def test_looks_like_block(self):
        self.assertTrue(baton.looks_like_block("Provider blocked the response",
                                               "provider.content-filter"))
        self.assertTrue(baton.looks_like_block("Provider blocked the response"))
        self.assertTrue(baton.looks_like_block("content filter matched"))
        self.assertFalse(baton.looks_like_block("quota exhausted", "provider.quota"))
        # Alibaba の入力検査（400）。上限ではないので制限にはせず、別プロバイダへ逃がす。
        alibaba = ('Provider request failed with HTTP 400: data: {"error":{"code":'
                   '"data_inspection_failed","message":"Input text data may contain '
                   'inappropriate content."}}')
        self.assertTrue(baton.looks_like_block(alibaba))
        self.assertFalse(baton.looks_like_limit(alibaba, for_routing=True))
        self.assertFalse(baton.looks_like_block("boom"))
        self.assertFalse(baton.looks_like_block(None))

    def test_avoid_expires(self):
        baton.note_avoid("p1", "m1", duration_ms=60_000)
        self.assertTrue(baton.is_avoided("p1", "m1"))
        self.assertFalse(baton.is_avoided("p1", "other"))
        self.assertFalse(baton.is_avoided("p1"))
        baton._avoid_until["p1/m1"] = int(time.time() * 1000) - 1000
        self.assertFalse(baton.is_avoided("p1", "m1"))
        self.assertNotIn("p1/m1", baton._avoid_until)
        baton.note_avoid("", "m1")
        baton.note_avoid("p1", "")
        self.assertEqual(baton._avoid_until, {})

    def test_fallback_prefers_other_provider_on_block(self):
        # 同額でも別プロバイダ（同じモデレーションを避ける）を選ぶ。
        baton.oc_request = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("no fetch expected")) if False else None
        models = [
            {"providerID": "xiaomi-token-plan-sgp", "id": "flash", "cost": []},
            {"providerID": "xiaomi-token-plan-sgp", "id": "pro", "cost": []},
            {"providerID": "opencode-go", "id": "a", "cost": [{"input": 1, "output": 1}]},
        ]

        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": models}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        baton.MODELS_FILE.write_text(json.dumps({"allow": [
            "xiaomi-token-plan-sgp/flash", "xiaomi-token-plan-sgp/pro",
            "opencode-go/a"]}), encoding="utf-8")
        out = baton.fallback_model(exclude="xiaomi-token-plan-sgp/flash",
                                   exclude_provider="xiaomi-token-plan-sgp")
        self.assertEqual((out["providerID"], out["id"]), ("opencode-go", "a"))
        # プロバイダ指定なしなら従来通り同プロバイダの別モデル。
        out = baton.fallback_model(exclude="xiaomi-token-plan-sgp/flash")
        self.assertEqual((out["providerID"], out["id"]),
                         ("xiaomi-token-plan-sgp", "pro"))

    def test_avoided_model_skipped(self):
        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"},
                                 {"providerID": "p2", "id": "m2"}]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        baton.note_avoid("p1", "m1")
        out = baton.fallback_model()
        self.assertEqual((out["providerID"], out["id"]), ("p2", "m2"))

    def test_prompt_retries_once_on_block(self):
        attempts = []

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "xiaomi-token-plan-sgp",
                                           "id": "mimo-v2.6-flash"}}}
            if path == "/api/model":
                return {"data": [{"providerID": "xiaomi-token-plan-sgp",
                                  "id": "mimo-v2.6-flash"},
                                 {"providerID": "xiaomi-token-plan-sgp",
                                  "id": "mimo-v2.6-pro"},
                                 {"providerID": "opencode-go",
                                  "id": "deepseek-v4.1-flash"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                if len(attempts) == 1:
                    raise baton.RelayError(
                        "OpenCode POST /api/session/ses_1/prompt が 400 を返しました: "
                        "Provider blocked the response", 400)
                return {"data": {"id": "msg_1"}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        out = handler.prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(out["modelSwitched"]["reason"], "blocked")
        self.assertEqual(out["itemID"], "msg_1")
        # ブロックは上限として記録しない（上限表示に出ない）。
        self.assertFalse(baton.limits_active())
        # 逃げ元は回避期間に入る（同じモデレーションに当たらない）。
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        # 自動復帰の対象にしない（解除期限が無いため）。
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_prompt_does_not_retry_block_twice(self):
        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                raise baton.RelayError("OpenCode POST が 400 を返しました: "
                                       "Provider blocked the response", 400)
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        with self.assertRaises(baton.RelayError):
            handler.prompt({"text": "hi", "sessionID": "ses_1"})


class SwitchIfBlockedTest(unittest.TestCase):
    """送信前に直前のブロック失敗を見て逃がす。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_return = dict(baton.AUTO_RETURN)
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(setattr, baton, "AUTO_RETURN", self.orig_return)

    def patch(self, newest, current=("xiaomi-token-plan-sgp", "mimo-v2.6-flash")):
        self.calls = []

        def fake(method, path, body=None, timeout=120):
            self.calls.append((method, path))
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": current[0], "id": current[1]}}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": [newest] if newest else []}
            if path == "/api/model":
                return {"data": [{"providerID": "xiaomi-token-plan-sgp",
                                  "id": "mimo-v2.6-flash"},
                                 {"providerID": "opencode-go",
                                  "id": "deepseek-v4.1-flash"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake

    def block_msg(self, provider="xiaomi-token-plan-sgp", model="mimo-v2.6-flash"):
        return {"type": "assistant",
                "model": {"providerID": provider, "id": model},
                "error": {"type": "provider.content-filter",
                          "message": "Provider blocked the response"}}

    def test_switches_to_other_provider(self):
        self.patch(self.block_msg())
        out = baton.switch_if_blocked("ses_1")
        self.assertEqual(out["from"], "xiaomi-token-plan-sgp/mimo-v2.6-flash")
        self.assertEqual(out["to"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(out["reason"], "blocked")
        self.assertIn(("POST", "/api/session/ses_1/model"), self.calls)
        self.assertTrue(baton.is_avoided("xiaomi-token-plan-sgp", "mimo-v2.6-flash"))
        self.assertFalse(baton.limits_active())
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_no_error_no_switch(self):
        self.patch({"type": "user", "text": "hi"})
        self.assertIsNone(baton.switch_if_blocked("ses_1"))
        self.assertNotIn(("POST", "/api/session/ses_1/model"), self.calls)

    def test_block_on_other_model_means_manual(self):
        # 使い手が既に変えたなら触らない。
        self.patch(self.block_msg(), current=("opencode-go", "deepseek-v4.1-flash"))
        self.assertIsNone(baton.switch_if_blocked("ses_1"))
        self.assertNotIn(("POST", "/api/session/ses_1/model"), self.calls)

    def test_aborted_is_ignored(self):
        msg = self.block_msg()
        msg["error"] = {"type": "aborted", "message": "Step interrupted"}
        self.patch(msg)
        self.assertIsNone(baton.switch_if_blocked("ses_1"))

    def test_limit_error_goes_through_limit_path(self):
        msg = {"type": "assistant",
               "model": {"providerID": "xiaomi-token-plan-sgp",
                         "id": "mimo-v2.6-flash"},
               "error": {"type": "provider.quota", "message": "quota exhausted"}}
        self.patch(msg)
        out = baton.switch_if_blocked("ses_1")
        # 制限として記録され、解除期限付きで切り替わる。
        self.assertTrue(baton.is_model_limited("xiaomi-token-plan-sgp",
                                               "mimo-v2.6-flash"))
        self.assertEqual(out["to"], "opencode-go/deepseek-v4.1-flash")
        self.assertIn("retryAt", out)
        self.assertIn("ses_1", baton.AUTO_RETURN)

    def test_no_alternative(self):
        baton._limit_state["providers"]["opencode-go"] = 9_999_999_999_999
        self.patch(self.block_msg())
        self.assertIsNone(baton.switch_if_blocked("ses_1"))

    def test_stale_block_switches_without_recording_avoid(self):
        # 古いブロック文面でも逃がし自体は行うが、回避記録は残さない。
        msg = self.block_msg()
        msg["time"] = {"created": int(time.time() * 1000)
                       - (baton.LIMIT_MESSAGE_STALE_MS + 60_000)}
        self.patch(msg)
        out = baton.switch_if_blocked("ses_1")
        self.assertEqual(out["reason"], "blocked")
        self.assertFalse(baton.is_avoided("xiaomi-token-plan-sgp",
                                          "mimo-v2.6-flash"))


class ClearAvoidWithLimitsTest(unittest.TestCase):
    """/limits/clear は制限に加えて回避記録（利用不可・認証）も消す。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_auth = dict(baton._auth_avoid_until)
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton._auth_avoid_until = {}
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", self.orig_auth)

    def test_clear_limits_also_clears_avoid_and_auth_avoid(self):
        baton.note_avoid("p1", "m1")
        baton.note_auth_provider("p2")
        out = baton.clear_limits()
        self.assertIn("p1/m1", out["cleared"])
        self.assertIn("p2", out["cleared"])
        self.assertFalse(baton.is_avoided("p1", "m1"))
        self.assertFalse(baton.is_avoided("p2"))

    def test_clear_limits_for_one_provider_keeps_other_avoids(self):
        baton.note_avoid("p1", "m1")
        baton.note_auth_provider("p2")
        out = baton.clear_limits("p1")
        self.assertEqual(out["cleared"], ["p1/m1"])
        self.assertFalse(baton.is_avoided("p1", "m1"))
        self.assertTrue(baton.is_avoided("p2"))


class PreferredRoutingTest(unittest.TestCase):
    """送信ごとに期限の近いサブスクへ寄せる（「送信ごとに寄せる」）。"""

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        self.orig_cache = dict(baton._limit_cache)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_return = dict(baton.AUTO_RETURN)
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(setattr, baton, "AUTO_RETURN", self.orig_return)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)

    def preset_cache(self, limits=None):
        if limits is None:
            now = int(time.time() * 1000)
            limits = {"go": {
                "rolling": {"percent": 6, "limited": False,
                            "resetsAt": now + 3600 * 1000},
                "weekly": {"percent": 2, "limited": False,
                           "resetsAt": now + 7 * 24 * 3600 * 1000},
                "monthly": {"percent": 51, "limited": False,
                            "resetsAt": now + 25 * 24 * 3600 * 1000},
            }}
        baton._limit_cache = {"at": time.time(), "limits": limits}

    def patch(self, current, models=None, allow=None):
        self.calls = []
        if allow is not None:
            baton.MODELS_FILE.write_text(json.dumps({"allow": allow}),
                                         encoding="utf-8")
        models = models if models is not None else [
            {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-flash"},
            {"providerID": "xiaomi-token-plan-sgp", "id": "mimo-v2.6-pro"},
            {"providerID": "opencode-go", "id": "muse-spark-1.3-contributor"},
            {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"},
        ]

        def fake(method, path, body=None, timeout=120):
            self.calls.append((method, path))
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": current[0], "id": current[1]}}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            if path == "/api/model":
                return {"data": models}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                return {"data": {"id": "msg_1"}}
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_prefers_nearest_deadline_provider(self):
        self.preset_cache()
        self.patch(["xiaomi-token-plan-sgp", "mimo-v2.6-flash"])
        provider, deadline = baton.preferred_provider()
        self.assertEqual(provider, "opencode-go")
        # rolling がいちばん近い期限。将来であることだけ見る（絶対値は流動的）。
        now_ms = int(time.time() * 1000)
        self.assertGreater(deadline, now_ms)
        self.assertLess(deadline, now_ms + 2 * 3600 * 1000)
        out = baton.switch_if_preferred("ses_1")
        self.assertEqual(out["from"], "xiaomi-token-plan-sgp/mimo-v2.6-flash")
        # provier 内ではいちばん安いモデルへ。
        self.assertEqual(out["to"], "opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(out["reason"], "preferred")

    def test_no_move_when_already_preferred(self):
        self.preset_cache()
        self.patch(["opencode-go", "deepseek-v4.1-flash"])
        self.assertIsNone(baton.switch_if_preferred("ses_1"))
        self.assertNotIn(("POST", "/api/session/ses_1/model"), self.calls)

    def test_no_move_when_preferred_limited(self):
        self.preset_cache()
        baton._limit_state["providers"]["opencode-go"] = 9_999_999_999_999
        self.patch(["xiaomi-token-plan-sgp", "mimo-v2.6-flash"])
        self.assertIsNone(baton.preferred_provider())
        self.assertIsNone(baton.switch_if_preferred("ses_1"))

    def test_no_move_without_limits_data(self):
        baton._limit_cache = {"at": time.time(), "limits": None}
        self.patch(["xiaomi-token-plan-sgp", "mimo-v2.6-flash"])
        self.assertIsNone(baton.preferred_provider())
        self.assertIsNone(baton.switch_if_preferred("ses_1"))

    def test_unmanaged_model_is_left_alone(self):
        # 許可リスト外（ローカル等）は寄せの対象外。勝手に動かさない。
        self.preset_cache()
        self.patch(["production", "production-llm"],
                   allow=["xiaomi-token-plan-sgp/mimo-v2.6-flash",
                          "opencode-go/muse-spark-1.3-contributor"])
        self.assertIsNone(baton.switch_if_preferred("ses_1"))
        self.assertNotIn(("POST", "/api/session/ses_1/model"), self.calls)

    def test_no_allowlist_manages_everything(self):
        # 許可リストが無いときは全て対象（絞り込みなし）。
        self.preset_cache()
        self.patch(["production", "production-llm"])
        out = baton.switch_if_preferred("ses_1")
        self.assertEqual(out["to"], "opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(out["reason"], "preferred")

    def test_prompt_moves_to_preferred(self):
        self.preset_cache()
        self.patch(["xiaomi-token-plan-sgp", "mimo-v2.6-flash"])
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(out["modelSwitched"]["to"],
                         "opencode-go/muse-spark-1.3-contributor")
        self.assertEqual(out["modelSwitched"]["reason"], "preferred")
        self.assertEqual(out["itemID"], "msg_1")
        # 期限順の寄せでは自動復帰の記録を作らない。
        self.assertEqual(baton.AUTO_RETURN, {})

    def test_limit_path_wins_over_preferred(self):
        # 上限中なら制限経路（解除期限・自動復帰付き）が先に発動する。
        self.preset_cache()
        baton._limit_state["providers"]["xiaomi-token-plan-sgp"] = 9_999_999_999_999
        baton._limit_checked_at = time.time()
        self.patch(["xiaomi-token-plan-sgp", "mimo-v2.6-flash"])
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertIn("retryAt", out["modelSwitched"])
        self.assertNotEqual(out["modelSwitched"].get("reason"), "preferred")
        self.assertIn("ses_1", baton.AUTO_RETURN)

    def test_return_path_wins_over_preferred(self):
        # 解除期限が来た自動復帰は、寄せより先に「元のモデル」へ戻す。
        # 寄せならいちばん安い muse になるところ、復帰は deepseek に戻す。
        self.preset_cache()
        baton.AUTO_RETURN["ses_1"] = {
            "from": "opencode-go/deepseek-v4.1-flash",
            "to": "xiaomi-token-plan-sgp/mimo-v2.6-flash",
            "until": int(time.time() * 1000) - 1000, "at": time.time()}
        self.patch(["xiaomi-token-plan-sgp", "mimo-v2.6-flash"])
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(out["modelSwitched"]["to"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(out["modelSwitched"]["reason"], "restored")


class RoutingPersistenceTest(unittest.TestCase):
    """再起動（デプロイ・自動更新）で制限・復帰・回避・上限キャッシュを引き継ぐ。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.orig_file = baton.ROUTING_FILE
        self.orig_persist = baton.ROUTING_PERSIST
        self.orig_state = dict(baton._limit_state)
        self.orig_avoid = dict(baton._avoid_until)
        self.orig_return = dict(baton.AUTO_RETURN)
        self.orig_cache = dict(baton._limit_cache)
        baton.ROUTING_FILE = Path(tmp.name) / "routing.json"
        baton.ROUTING_PERSIST = True
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        baton._limit_cache = {"at": 0.0, "limits": None}
        self.addCleanup(setattr, baton, "ROUTING_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "ROUTING_PERSIST", self.orig_persist)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(setattr, baton, "_avoid_until", self.orig_avoid)
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(setattr, baton, "AUTO_RETURN", self.orig_return)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)

    def wipe_memory(self):
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        baton._limit_cache = {"at": 0.0, "limits": None}

    def test_round_trip(self):
        future = int(time.time() * 1000) + 3600 * 1000
        baton.note_limit_text("quota exhausted", "p1", "m1", etype="provider.quota")
        baton.note_avoid("p2", "m2")
        baton._limit_state["providers"]["p9"] = 9_999_999_999_999
        baton.note_auto_return("ses_1", "p9/m9", "p2/m2")
        baton._limit_cache = {"at": time.time(), "limits": {"go": {"weekly": {}}}}
        baton.save_routing_state()
        self.assertTrue(baton.ROUTING_FILE.exists())
        self.wipe_memory()
        baton.load_routing_state()
        self.assertIn("p9", baton.limit_state()["providers"])
        self.assertTrue(baton.is_avoided("p2", "m2"))
        entry = baton.AUTO_RETURN.get("ses_1")
        self.assertEqual((entry["from"], entry["to"]), ("p9/m9", "p2/m2"))
        self.assertEqual(baton._limit_cache["limits"], {"go": {"weekly": {}}})

    def test_expired_entries_dropped(self):
        past = int(time.time() * 1000) - 1000
        baton.ROUTING_FILE.write_text(json.dumps({
            "providers": {"p1": past}, "models": {"p2/m2": past},
            "avoid": {"p3/m3": past}, "auto_return": {},
            "limits_cache": {"at": 0, "limits": None},
        }), encoding="utf-8")
        baton.load_routing_state()
        self.assertEqual(baton.limit_state(), {"providers": {}, "models": {}})
        self.assertFalse(baton.is_avoided("p3", "m3"))

    def test_stale_auto_return_dropped(self):
        old = time.time() - 8 * 24 * 3600
        baton.ROUTING_FILE.write_text(json.dumps({
            "providers": {}, "models": {},
            "auto_return": {"ses_old": {"from": "p1/m1", "to": "p2/m2",
                                        "until": int((old - 1000) * 1000),
                                        "at": old}},
            "avoid": {}, "limits_cache": {"at": 0, "limits": None},
        }), encoding="utf-8")
        baton.load_routing_state()
        self.assertNotIn("ses_old", baton.AUTO_RETURN)

    def test_long_limit_auto_return_survives(self):
        # 解除期限が7日より先（月次上限）の記録は、記録から7日を過ぎても
        # 解除まで残す（解除後に元のモデルへ戻すため）。
        old = time.time() - 8 * 24 * 3600
        future = int((time.time() + 20 * 24 * 3600) * 1000)
        baton.ROUTING_FILE.write_text(json.dumps({
            "providers": {}, "models": {},
            "auto_return": {"ses_long": {"from": "p1/m1", "to": "p2/m2",
                                         "until": future, "at": old}},
            "avoid": {}, "limits_cache": {"at": 0, "limits": None},
        }), encoding="utf-8")
        baton.load_routing_state()
        self.assertIn("ses_long", baton.AUTO_RETURN)

    def test_corrupt_and_missing_file(self):
        baton.ROUTING_FILE.write_text("not json{", encoding="utf-8")
        baton.load_routing_state()  # raise しない
        self.assertEqual(baton.AUTO_RETURN, {})
        baton.ROUTING_FILE.unlink()
        baton.load_routing_state()  # raise しない

    def test_save_disabled(self):
        baton.ROUTING_PERSIST = False
        baton.note_limit_text("quota exhausted", "p1", "m1")
        self.assertFalse(baton.ROUTING_FILE.exists())

    def test_save_failure_is_silent(self):
        blocker = baton.ROUTING_FILE.parent / "blocker"
        blocker.write_text("x", encoding="utf-8")
        baton.ROUTING_FILE = blocker / "routing.json"
        baton.note_limit_text("quota exhausted", "p1", "m1")
        # 例外が出ず、メモリの記録は残る。
        self.assertTrue(baton.is_model_limited("p1", "m1"))


def extract(name):
    source = (ROOT / "baton").read_text(encoding="utf-8")
    match = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    ).search(source)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class SwitchedMessageJsTest(unittest.TestCase):
    def run_script(self, body):
        script = extract("limitResetText") + extract("switchedMessage") + body
        proc = subprocess.run(["node", "-e", script],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_no_switch_no_message(self):
        self.run_script(r'''
if (switchedMessage(null) !== "" || switchedMessage({}) !== "") { process.exit(1); }
console.log("ok");
''')

    def test_switch_without_deadline(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", retryAt: 0 });
if (text !== "利用上限のため p2/m2 に切り替えました。") {
  console.error(text); process.exit(1);
}
console.log("ok");
''')

    def test_switch_with_deadline(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", retryAt: 1796600000000 });
if (!text.startsWith("利用上限のため p2/m2 に切り替えました。（p1/m1 は ")) {
  console.error(text); process.exit(1);
}
if (!text.endsWith(" に解除）")) { console.error(text); process.exit(1); }
console.log("ok");
''')

    def test_restored_message(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p2/m2", to: "p1/m1", reason: "restored" });
if (text !== "制限が解除されたので p1/m1 に戻しました。") {
  console.error(text); process.exit(1);
}
console.log("ok");
''')

    def test_blocked_message(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", reason: "blocked" });
if (text !== "プロバイダのブロックのため p2/m2 に切り替えました。") {
  console.error(text); process.exit(1);
}
console.log("ok");
''')

    def test_auth_message(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", reason: "auth" });
if (text !== "認証の失敗のため p2/m2 に切り替えました。") {
  console.error(text); process.exit(1);
}
console.log("ok");
''')

    def test_unavailable_message(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", reason: "unavailable" });
if (text !== "このモデルは利用できないため p2/m2 に切り替えました。") {
  console.error(text); process.exit(1);
}
console.log("ok");
''')

    def test_preferred_message(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", reason: "preferred" });
if (text !== "期限の近いサブスクを使うため p2/m2 に切り替えました。") {
  console.error(text); process.exit(1);
}
const routing = switchedMessage({ from: "p1/m1", to: "p2/m2", reason: "preferred", rule: "routing" });
if (routing !== "routing.preferred に従い p2/m2 に切り替えました。") {
  console.error(routing); process.exit(1);
}
console.log("ok");
''')

    def test_limited_option_shows_deadline(self):
        script = (extract("modelKey") + extract("modelPriceLabel")
                  + extract("limitResetText") + extract("fillModelSelect") + r'''
function el(tag) {
  return { tag, children: [], value: "", textContent: "", label: "", selected: false,
    disabled: false,
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const sel = el("select");
fillModelSelect(sel, [
  { providerID: "p1", id: "m1", name: "M1", price: 0, limited: true, limitedUntil: 1796600000000 },
  { providerID: "p1", id: "m2", name: "M2", price: 0 },
], {});
const opts = sel.children[1].children;
if (!opts[0].textContent.includes("上限中・") || !opts[0].textContent.includes("解除")) {
  console.error("deadline label failed: " + opts[0].textContent); process.exit(1);
}
if (opts[0].disabled !== true) { console.error("limited not disabled"); process.exit(1); }
if (opts[1].textContent !== "M2 · 無料") { console.error("normal option changed"); process.exit(1); }
console.log("ok");
''')
        proc = subprocess.run(["node", "-e", script],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_avoided_option_shows_deadline(self):
        script = (extract("modelKey") + extract("modelPriceLabel")
                  + extract("limitResetText") + extract("fillModelSelect") + r'''
function el(tag) {
  return { tag, children: [], value: "", textContent: "", label: "", selected: false,
    disabled: false,
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const sel = el("select");
fillModelSelect(sel, [
  { providerID: "p1", id: "m1", name: "M1", price: 0, avoided: true, avoidedUntil: 1796600000000 },
  { providerID: "p1", id: "m2", name: "M2", price: 0 },
], {});
const opts = sel.children[1].children;
if (!opts[0].textContent.includes("一時回避中・") || !opts[0].textContent.includes("解除")) {
  console.error("avoid label failed: " + opts[0].textContent); process.exit(1);
}
if (opts[0].disabled !== true) { console.error("avoided not disabled"); process.exit(1); }
if (opts[1].textContent !== "M2 · 無料") { console.error("normal option changed"); process.exit(1); }
console.log("ok");
''')
        proc = subprocess.run(["node", "-e", script],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class MonthlyLimitRecoveryTest(unittest.TestCase):
    """月次上限（OpenCode Go monthly）を長めに避け、再発で延ばす。

    OpenCode の 429 は
    「OpenCode Go monthly usage limit reached. Switch to a free model, or turn
    on Extra Usage ...」で、`resets at <ISO>` を持たない。短く避けると
    自動復帰→429→赤いエラーを繰り返すので、1時間→6時間→24時間と延ばす
    （解除済みならモデル選択か「上限の記録を消す」で即解除できる）。
    """

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_return = dict(baton.AUTO_RETURN)
        baton._limit_state = {"providers": {}, "models": {}}
        baton.AUTO_RETURN.clear()
        baton.ROUTING_PERSIST = False
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        self.addCleanup(baton.AUTO_RETURN.clear)

    MONTHLY = ("[429] リクエストが失敗しました（muse-spark-1.3-contributor）: "
               "OpenCode Go monthly usage limit reached. Switch to a free model, "
               "or turn on Extra Usage on the Go page in OpenCode Console to keep going.")

    def _remaining(self, provider_id, model_id):
        until = baton.limit_until(provider_id, model_id)
        return until - int(time.time() * 1000)

    def _message(self, text, created, provider="opencode-go",
                 model="muse-spark-1.3-contributor", etype="provider.go-limit"):
        return {"type": "assistant", "model": {"providerID": provider, "id": model},
                "error": {"type": etype, "message": text},
                "time": {"created": created}}

    def test_monthly_without_reset_blocks_an_hour(self):
        self.assertTrue(baton.note_limit_text(self.MONTHLY, "opencode-go",
                                              "muse-spark-1.3-contributor"))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 59 * 60 * 1000)
        self.assertLess(remaining, 61 * 60 * 1000)
        # プロバイダ全体（Go はプラン単位）を避ける点は変えない。
        self.assertTrue(baton.is_model_limited("opencode-go", "deepseek-v4.1-flash"))

    def test_weekly_without_reset_keeps_default(self):
        self.assertTrue(baton.note_limit_text("quota exhausted", "p1", "m1"))
        remaining = self._remaining("p1", "m1")
        self.assertGreater(remaining, 5 * 3600 * 1000)

    def test_monthly_with_explicit_reset_uses_it(self):
        reset = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)
        text = self.MONTHLY.replace(
            "to keep going.", "to keep going. resets at "
            + reset.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertTrue(baton.note_limit_text(text, "opencode-go", "muse-spark-1.3-contributor"))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 47 * 3600 * 1000)

    def _fake_oc(self, prompts=None, provider="opencode-go",
                 model="muse-spark-1.3-contributor"):
        """送信は必ず通り、他は空を返す偽の OpenCode。"""
        prompts = prompts if prompts is not None else []

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/ses_1/prompt":
                prompts.append(body)
                return {"data": {"id": "msg_1"}}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": provider, "id": model}}}
            if path == "/api/model":
                return {"data": [{"providerID": provider, "id": model}]}
            if path.startswith("/api/session/ses_1/message"):
                return {"data": []}
            if path == "/api/session/active":
                return {"data": {}}
            if path == "/api/config":
                return []
            return {}

        return fake

    def test_prompt_acceptance_keeps_opencode_go_plan_limit_and_strikes(self):
        # OpenCode Go の monthly/weekly limit は推論の実行中に非同期で出る。
        # 送信の受理で解除すると再発の段階がリセットされ、1時間おきに
        # 上限へ当たり続ける（2026-12-21 実測）。
        now = int(time.time() * 1000)
        self.assertTrue(baton.note_limit_error(
            self._message(self.MONTHLY, now - 20 * 60_000)))
        baton.oc_request = self._fake_oc()
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        out = handler.prompt({"sessionID": "ses_1", "text": "hi"})
        self.assertEqual(out["itemID"], "msg_1")
        self.assertTrue(baton.is_model_limited(
            "opencode-go", "muse-spark-1.3-contributor"))
        self.assertEqual(baton._limit_state["strikes"]["opencode-go"]["n"], 1)
        # 10分後の再発は別の失敗として数え、6時間へ延ばす。
        self.assertTrue(baton.note_limit_error(
            self._message(self.MONTHLY, now - 10 * 60_000)))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 5 * 3600 * 1000)
        self.assertLess(remaining, 6 * 3600 * 1000)

    def test_successful_send_clears_non_plan_limit(self):
        baton.note_limit_text("quota exhausted", "p2", "m2")
        baton.oc_request = self._fake_oc(provider="p2", model="m2")
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        out = handler.prompt({"sessionID": "ses_1", "text": "hi"})
        self.assertEqual(out["itemID"], "msg_1")
        self.assertFalse(baton.is_model_limited("p2", "m2"))
        self.assertNotIn("p2", baton.limit_state()["providers"])

    def test_successful_send_clears_only_that_provider(self):
        baton.note_limit_text("quota exhausted", "p2", "m2")
        baton.note_limit_text("quota exhausted", "p3", "m3")
        baton.oc_request = self._fake_oc(provider="p2", model="m2")
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        handler.prompt({"sessionID": "ses_1", "text": "hi"})
        # 通ったモデルのプロバイダだけ消す。無関係な制限は残す。
        self.assertFalse(baton.is_model_limited("p2", "m2"))
        self.assertTrue(baton.is_model_limited("p3", "m3"))

    def test_manual_switch_clears_limit(self):
        baton.note_limit_text(self.MONTHLY, "opencode-go", "muse-spark-1.3-contributor")

        def fake(method, path, body=None, timeout=120):
            self.assertEqual(path, "/api/session/ses_1/model")
            return {"data": {}}

        baton.oc_request = fake
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        handler.switch_session_model("ses_1", {"providerID": "opencode-go",
                                               "id": "muse-spark-1.3-contributor"})
        self.assertFalse(baton.is_model_limited("opencode-go", "muse-spark-1.3-contributor"))

    def test_cleared_limit_allows_sending_again(self):
        baton.note_limit_text(self.MONTHLY, "opencode-go", "muse-spark-1.3-contributor")
        self.assertTrue(baton.clear_limit("opencode-go", "muse-spark-1.3-contributor"))
        self.assertEqual(baton.limit_state(), {"providers": {}, "models": {}})
        self.assertFalse(baton.clear_limit("opencode-go", "muse-spark-1.3-contributor"))

    def test_clear_all_limits(self):
        baton.note_limit_text(self.MONTHLY, "opencode-go", "muse-spark-1.3-contributor")
        baton.note_limit_text("quota exhausted", "p2", "m2")
        out = baton.clear_limits()
        self.assertEqual(sorted(out["cleared"]), ["opencode-go", "p2"])
        self.assertEqual(baton.limit_state(), {"providers": {}, "models": {}})

    def test_clear_limits_for_one_provider_keeps_others(self):
        baton.note_limit_text(self.MONTHLY, "opencode-go", "muse-spark-1.3-contributor")
        baton.note_limit_text("quota exhausted", "p2", "m2")
        out = baton.clear_limits("opencode-go")
        self.assertEqual(out["cleared"], ["opencode-go"])
        self.assertFalse(baton.is_model_limited("opencode-go", "muse-spark-1.3-contributor"))
        self.assertTrue(baton.is_model_limited("p2", "m2"))

    def test_clear_limits_when_nothing_recorded(self):
        self.assertEqual(baton.clear_limits()["cleared"], [])

    def test_repeated_scan_keeps_the_same_deadline(self):
        # 会話を開くたびに /messages の走査で同じ文面を読む。期限が now 起点で
        # 延びると、開いている間ずっと「上限中」から抜けられない。
        created = int(time.time() * 1000) - 60_000
        msg = self._message(self.MONTHLY, created)
        self.assertTrue(baton.note_limit_error(msg))
        first = baton.limit_until("opencode-go", "muse-spark-1.3-contributor")
        self.assertTrue(baton.note_limit_error(msg))
        second = baton.limit_until("opencode-go", "muse-spark-1.3-contributor")
        self.assertEqual(first, second)
        # 起点は観測時刻なので、1分前の文面なら残りは約59分。
        remaining = first - int(time.time() * 1000)
        self.assertGreater(remaining, 58 * 60 * 1000)
        self.assertLess(remaining, 60 * 60 * 1000)

    def test_monthly_repeats_escalate_the_block(self):
        # 解除後すぐ再発するたびに長く避ける（1時間 → 6時間）。
        now = int(time.time() * 1000)
        self.assertTrue(baton.note_limit_error(self._message(self.MONTHLY,
                                                             now - 15 * 60_000)))
        self.assertLess(self._remaining("opencode-go", "muse-spark-1.3-contributor"),
                        61 * 60 * 1000)
        self.assertTrue(baton.note_limit_error(self._message(self.MONTHLY,
                                                             now - 5 * 60_000)))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 5 * 3600 * 1000)
        self.assertLess(remaining, 6 * 3600 * 1000)

    def test_monthly_third_hit_caps_at_a_day(self):
        now = int(time.time() * 1000)
        for offset in (30 * 60_000, 20 * 60_000, 10 * 60_000):
            baton.note_limit_error(self._message(self.MONTHLY, now - offset))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 23 * 3600 * 1000)
        self.assertLessEqual(remaining, 24 * 3600 * 1000)

    def test_monthly_escalation_survives_more_than_a_day(self):
        # 24時間の最終段階まで来たあと、次の再発確認は約24時間後になる。
        # わずかな遅れで窓の外に出て1時間へ戻らないよう、月次は長い窓を使う。
        now_ms = int(time.time() * 1000)
        baton._limit_state["strikes"] = {
            "opencode-go": {"n": 2, "at": now_ms - 25 * 3600 * 1000,
                            "monthly": True},
        }
        self.assertTrue(baton.note_limit_text(
            self.MONTHLY, "opencode-go", "muse-spark-1.3-contributor"))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 23 * 3600 * 1000)
        self.assertLessEqual(remaining, 24 * 3600 * 1000)

    def test_live_failure_then_scan_is_one_hit(self):
        # 送信時の失敗（観測時刻なし）の直後に、同じ失敗が履歴走査で
        # 読み返される。同じ出来事を2回数えると、1回の失敗で6時間に
        # 延んでしまう。
        now = int(time.time() * 1000)
        self.assertTrue(baton.note_limit_text(self.MONTHLY, "opencode-go",
                                              "muse-spark-1.3-contributor"))
        first = baton.limit_until("opencode-go", "muse-spark-1.3-contributor")
        msg = self._message(self.MONTHLY, now)
        self.assertTrue(baton.note_limit_error(msg))
        self.assertEqual(baton.limit_until("opencode-go", "muse-spark-1.3-contributor"),
                         first)
        self.assertEqual(baton._limit_state["strikes"]["opencode-go"]["n"], 1)

    def test_clear_resets_escalation(self):
        now = int(time.time() * 1000)
        baton.note_limit_error(self._message(self.MONTHLY, now - 120_000))
        baton.note_limit_error(self._message(self.MONTHLY, now - 60_000))
        baton.clear_limits("opencode-go")
        self.assertTrue(baton.note_limit_error(self._message(self.MONTHLY, now)))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertLess(remaining, 61 * 60 * 1000)

    def test_half_hour_old_monthly_message_still_blocks(self):
        created = int(time.time() * 1000) - 30 * 60_000
        self.assertTrue(baton.note_limit_error(self._message(self.MONTHLY, created)))
        remaining = self._remaining("opencode-go", "muse-spark-1.3-contributor")
        self.assertGreater(remaining, 28 * 60 * 1000)
        self.assertLess(remaining, 31 * 60 * 1000)

    def test_half_hour_old_weekly_message_still_blocks(self):
        created = int(time.time() * 1000) - 30 * 60_000
        msg = {"type": "assistant", "model": {"providerID": "p1", "id": "m1"},
               "error": {"type": "provider.quota", "message": "quota exhausted"},
               "time": {"created": created}}
        self.assertTrue(baton.note_limit_error(msg))
        remaining = self._remaining("p1", "m1")
        self.assertGreater(remaining, 5 * 3600 * 1000)
        self.assertLess(remaining, 6 * 3600 * 1000)


class LimitTextDetectionTest(unittest.TestCase):
    """上限文面の判別と解除時刻の読み取りを広げる。

    プロバイダごとに文面は揺れる。insufficient credits（Anthropic・
    OpenRouter 系）や resource_exhausted（Google 系）、limit reached といった
    揺れも上限として拾う。一方 "Rate limit exceeded" は上限ではなく
    一時的なレート制限のまま保つ。解除時刻は 12時間表記・日付なしの時刻・
    相対表記も読む。
    """

    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        baton._limit_state = {"providers": {}, "models": {}}
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)
        # 30分前を観測時刻にする。未来の時刻は base が now に寄るため。
        # （1時間ちょうどだと実行中の経過ミリ秒で stale 判定が揺れる）
        self.base_ms = int((time.time() - 1800) * 1000)

    def test_strong_markers_are_quota_and_provider_wide(self):
        for text in ("Insufficient credits. Add credits to continue.",
                     "Your credit balance is too low to access the API.",
                     "429 RESOURCE_EXHAUSTED: Resource has been exhausted",
                     "You exceeded your current quota, please check your plan"):
            with self.subTest(text=text):
                self.assertTrue(baton.looks_like_limit(text))
                self.assertTrue(baton.note_limit_text(
                    text, "openrouter", "deepseek-v4.1-flash",
                    observed_ms=self.base_ms))
                self.assertIn("openrouter", baton.limit_state()["providers"])
                baton.clear_limits("openrouter")

    def test_limit_reached_is_quota_but_rate_limit_stays_temporary(self):
        self.assertTrue(baton.looks_like_limit("Monthly message limit reached."))
        self.assertTrue(baton.looks_like_limit("Daily limit reached for glm-5.4"))
        self.assertTrue(baton.looks_like_limit("You've reached your limit"))
        self.assertTrue(baton.looks_like_limit("You've hit your limit"))
        self.assertFalse(baton.looks_like_limit("Rate limit exceeded"))
        self.assertFalse(baton.looks_like_limit(
            "This request would exceed the rate limit. Please try again later."))
        self.assertTrue(baton.note_limit_text(
            "Daily limit reached for glm-5.4", "p1", "m1",
            observed_ms=self.base_ms))
        self.assertIn("p1", baton.limit_state()["providers"])

    def test_12h_reset_with_date_reads_local_time(self):
        for text, expected in (
                ("Your limit resets at 2026-12-17 1:23 PM",
                 datetime.datetime(2026, 12, 17, 13, 23)),
                ("resets on 2026-12-17 at 09:30:15 am",
                 datetime.datetime(2026, 12, 17, 9, 30, 15)),
                ("resets at 2026-12-18 12:30 am",
                 datetime.datetime(2026, 12, 18, 0, 30)),
                ("resets at 2026-12-17 12:30 pm",
                 datetime.datetime(2026, 12, 17, 12, 30))):
            with self.subTest(text=text):
                self.assertEqual(
                    baton._parse_reset_ms(text, self.base_ms),
                    int(expected.timestamp() * 1000))

    def test_dateless_reset_reads_next_occurrence(self):
        out = baton._parse_reset_ms("Your limit resets at 5:00 PM", self.base_ms)
        self.assertGreater(out - self.base_ms, 0)
        self.assertLessEqual(out - self.base_ms, 24 * 3600 * 1000)
        self.assertEqual(datetime.datetime.fromtimestamp(out / 1000).hour, 17)
        out = baton._parse_reset_ms("Quota resets at 01:23:45", self.base_ms)
        self.assertEqual(datetime.datetime.fromtimestamp(out / 1000).hour, 1)

    def test_relative_duration_reads_as_absolute(self):
        self.assertEqual(
            baton._parse_reset_ms("Please try again in 45 seconds.", self.base_ms),
            self.base_ms + 45_000)
        self.assertEqual(
            baton._parse_reset_ms("Your weekly limit resets in 2 days", self.base_ms),
            self.base_ms + 2 * 86400_000)
        self.assertEqual(
            baton._parse_reset_ms("Retry after 1h30m", self.base_ms),
            self.base_ms + 5400_000)
        self.assertEqual(
            baton._parse_reset_ms("Resets in 45 days", self.base_ms), 0)

    def test_relative_reset_overrides_guess_for_quota(self):
        self.assertTrue(baton.note_limit_text(
            "Your weekly usage limit resets in 2 days", "p1", "m1",
            observed_ms=self.base_ms))
        self.assertEqual(baton.limit_state()["providers"]["p1"],
                         self.base_ms + 2 * 86400_000)

    def test_rate_limit_honors_stated_duration(self):
        self.assertTrue(baton.note_limit_text(
            "This request would exceed the rate limit. "
            "Please try again in 12 seconds.", "p1", "m1",
            observed_ms=self.base_ms))
        # 観測時刻が30分前なので記録は直ちに期限切れになる。limit_state()
        # は期限切れを捨てるため、記録そのものを読む。
        self.assertEqual(baton._limit_state["models"]["p1/m1"],
                         self.base_ms + 12_000)
        self.assertNotIn("p1", baton._limit_state["providers"])

    def test_rate_limit_without_duration_keeps_two_minutes(self):
        self.assertTrue(baton.note_limit_text(
            "Rate limit exceeded. Please try again later.", "p1", "m1",
            observed_ms=self.base_ms))
        self.assertEqual(baton._limit_state["models"]["p1/m1"],
                         self.base_ms + 120_000)

    def test_rate_limit_duration_is_capped_at_default(self):
        self.assertTrue(baton.note_limit_text(
            "Rate limit exceeded. Try again in 23 hours.", "p1", "m1",
            observed_ms=self.base_ms))
        self.assertEqual(baton.limit_state()["models"]["p1/m1"],
                         self.base_ms + baton.LIMIT_DEFAULT_MS)

    def test_naive_date_time_uses_utc8_only_for_zai(self):
        text = "Your limit resets on 2026-12-17 01:23:45"
        # 「limit resets」だけでも上限とみなす（usage limit 等の語が無い文面）。
        self.assertTrue(baton.looks_like_limit(text))
        self.assertEqual(
            baton._parse_reset_ms(text, self.base_ms, "zai-coding-plan"),
            int(datetime.datetime(
                2026, 12, 17, 1, 23, 45,
                tzinfo=datetime.timezone(datetime.timedelta(hours=8))
            ).timestamp() * 1000))
        self.assertEqual(
            baton._parse_reset_ms(text, self.base_ms, "opencode-go"),
            int(datetime.datetime(2026, 12, 17, 1, 23, 45).timestamp() * 1000))

    def test_tz_qualified_times_are_not_guessed_as_naive(self):
        # タイムゾーン表記が続くときは、表記なしの規則で誤読しない。
        iso = baton._parse_reset_ms(
            "Your limit will reset at 2026-12-17T01:23:45Z", self.base_ms)
        self.assertEqual(iso, int(datetime.datetime(
            2026, 12, 17, 1, 23, 45,
            tzinfo=datetime.timezone.utc).timestamp() * 1000))
        for text in ("resets at 2026-12-17 01:23:45.000Z",
                     "resets at 01:23:45Z",
                     "resets on 2026-12-17 01:23:45 +08:00"):
            with self.subTest(text=text):
                self.assertEqual(baton._parse_reset_ms(text, self.base_ms), 0)


if __name__ == "__main__":
    unittest.main()
