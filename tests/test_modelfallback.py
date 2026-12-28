import importlib.machinery
import importlib.util
import datetime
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
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

def _future_reset_iso(hours=6):
    # ハードコードした解除時刻は日が経つと過去になり、期限切れとして捨てられる。
    # テストの意図（将来の解除）を保つため、実行時に組み立てる。
    dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


WEEKLY = ("You've reached your weekly usage limit for your plan. "
          f"Your limit resets at {_future_reset_iso()}. Please wait.")


def assistant_fail(message, provider="opencode-go", model="deepseek-v4.1-flash",
                   etype="provider.quota", status=429):
    return {"type": "assistant", "id": "m1", "finish": "error", "content": [],
            "model": {"providerID": provider, "id": model},
            "error": {"type": etype, "message": message, "status": status}}


class LimitStateTest(unittest.TestCase):
    def setUp(self):
        self.orig = dict(baton._limit_state)
        self.orig_checked = baton._limit_checked_at
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_checked_at = 0.0

    def tearDown(self):
        baton._limit_state = self.orig
        baton._limit_checked_at = self.orig_checked

    def test_weekly_limit_marks_provider(self):
        self.assertTrue(baton.note_limit_error(assistant_fail(WEEKLY)))
        self.assertTrue(baton.is_model_limited("opencode-go", "anything"))
        state = baton.limit_state()
        self.assertIn("opencode-go", state["providers"])
        # 解時刻は文面の resets at から取る（実行時より未来のはず）。
        self.assertGreater(state["providers"]["opencode-go"], int(time.time() * 1000))

    def test_model_budget_limit_marks_only_model(self):
        baton.note_limit_error(assistant_fail(
            "model budget limit reached", etype="provider.model-budget-limit"))
        self.assertTrue(baton.is_model_limited("opencode-go", "deepseek-v4.1-flash"))
        self.assertFalse(baton.is_model_limited("opencode-go", "other-model"))

    def test_plain_rate_limit_is_short_and_model_only(self):
        before = int(__import__("time").time() * 1000)
        baton.note_limit_error(assistant_fail("Rate limit exceeded. Please try again later."))
        state = baton.limit_state()
        self.assertNotIn("opencode-go", state["providers"])
        until = state["models"].get("opencode-go/deepseek-v4.1-flash")
        self.assertIsNotNone(until)
        # 数分だけ避ける（長くプロバイダごと避けると害になる）。
        self.assertGreater(until, before + 60_000)
        self.assertLess(until, before + 600_000)

    def test_unrelated_error_is_ignored(self):
        self.assertFalse(baton.note_limit_error(assistant_fail(
            "The request body did not arrive in time.", status=400,
            etype="provider.internal")))
        self.assertFalse(baton.note_limit_error(None))
        self.assertFalse(baton.note_limit_error({"type": "user", "text": "hi"}))
        self.assertFalse(baton.limits_active())

    def test_expired_entries_dropped(self):
        baton._limit_state["providers"]["p1"] = 1
        baton._limit_state["models"]["p1/m1"] = 1
        self.assertEqual(baton.limit_state(), {"providers": {}, "models": {}})
        self.assertFalse(baton.limits_active())

    def test_usage_limits_marks_provider_and_clears(self):
        baton.note_usage_limits({"go": {"weekly": {"limited": True, "resetsAt": 1}}})
        self.assertFalse(baton.limits_active())  # 過去の時刻は無視
        future = int(__import__("time").time() * 1000) + 60_000
        baton.note_usage_limits({"go": {"weekly": {"limited": True, "resetsAt": future}}})
        self.assertTrue(baton.is_model_limited("opencode-go", "m1"))
        baton.note_usage_limits({"go": {"weekly": {"limited": False, "resetsAt": future}}})
        self.assertFalse(baton.limits_active())
        baton.note_usage_limits(None)
        baton.note_usage_limits({"nope": 1})

    def test_parse_reset_ms(self):
        self.assertEqual(baton._parse_reset_ms("no timestamp here"), 0)
        self.assertGreater(baton._parse_reset_ms(WEEKLY), 0)


class FallbackModelTest(unittest.TestCase):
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

    def patch_models(self, models):
        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": models}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake

    def allow(self, keys):
        baton.MODELS_FILE.write_text(json.dumps({"allow": keys}), encoding="utf-8")

    def test_no_limit_returns_first_candidate(self):
        # 制限が無ければ呼び出し側が切り替えないので、先頭を返すだけ。
        self.patch_models([{"providerID": "p1", "id": "m1"}])
        self.assertEqual(baton.fallback_model()["id"], "m1")

    def test_limited_provider_is_skipped_in_allow_order(self):
        self.patch_models([
            {"providerID": "opencode-go", "id": "a"},
            {"providerID": "commandcode", "id": "b"},
            {"providerID": "xiaomi-token-plan-sgp", "id": "c"},
        ])
        self.allow(["opencode-go/a", "commandcode/b", "xiaomi-token-plan-sgp/c"])
        baton._limit_state["providers"]["opencode-go"] = 9_999_999_999_999
        baton._limit_state["providers"]["commandcode"] = 9_999_999_999_999
        alt = baton.fallback_model()
        self.assertEqual((alt["providerID"], alt["id"]),
                         ("xiaomi-token-plan-sgp", "c"))

    def test_exclude_current(self):
        self.patch_models([
            {"providerID": "p1", "id": "m1"},
            {"providerID": "p2", "id": "m2"},
        ])
        self.assertEqual(baton.fallback_model(exclude="p2/m2")["id"], "m1")
        # 両方が上限なら切り替え先が無い。
        baton._limit_state["models"]["p1/m1"] = 9_999_999_999_999
        baton._limit_state["models"]["p2/m2"] = 9_999_999_999_999
        self.assertIsNone(baton.fallback_model(exclude="p2/m2"))

    def test_fallback_picks_cheapest(self):
        # 切り替え先はコスパ順（価格の安い順）。
        self.patch_models([
            {"providerID": "p1", "id": "dear", "cost": [{"input": 5, "output": 15}]},
            {"providerID": "p2", "id": "cheap", "cost": [{"input": 0.1, "output": 0.2}]},
            {"providerID": "p3", "id": "mid", "cost": [{"input": 1, "output": 1}]},
        ])
        self.allow(["p1/dear", "p2/cheap", "p3/mid"])
        self.assertEqual(baton.fallback_model()["id"], "cheap")
        # 上限中のものは飛ばして次の安い方へ。
        baton._limit_state["models"]["p2/cheap"] = 9_999_999_999_999
        self.assertEqual(baton.fallback_model()["id"], "mid")


class HandlerBits(unittest.TestCase):
    def setUp(self):
        self.orig_oc = baton.oc_request
        self.orig_state = dict(baton._limit_state)
        self.orig_file = baton.MODELS_FILE
        self.orig_cache = dict(baton._limit_cache)
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_cache = {"at": 0.0, "limits": None}
        # 自動復帰の記録がテストを跨いで漏れないようにする。
        baton.AUTO_RETURN.clear()
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(setattr, baton, "_limit_cache", self.orig_cache)
        # 実機の models.json（許可リスト）を読まないよう一時ファイルへ向ける。
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_switch_if_limited_without_limit(self):
        baton.oc_request = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("should not call OpenCode"))
        self.assertIsNone(baton.switch_if_limited("ses_1"))

    def test_switch_if_limited_switches(self):
        baton._limit_state["providers"]["opencode-go"] = 9_999_999_999_999
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            if path == "/api/experimental/usage/limits":
                return {"go": {"weekly": {"limited": True, "resetsAt": 9_999_999_999_999}}}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "opencode-go", "id": "a"}}}
            if path == "/api/model":
                return {"data": [{"providerID": "opencode-go", "id": "a"},
                                 {"providerID": "p2", "id": "b"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        # TTL を跨ぐと usage/limits を取り直す。
        baton._limit_checked_at = 0.0
        out = baton.switch_if_limited("ses_1")
        self.assertEqual(out["from"], "opencode-go/a")
        self.assertEqual(out["to"], "p2/b")
        # 元のモデルの解除期限が付く（いつ戻れるか）。
        self.assertEqual(out["retryAt"], 9_999_999_999_999)
        self.assertGreater(out["retryAfterMs"], 0)
        self.assertIn(("POST", "/api/session/ses_1/model",
                       {"model": {"providerID": "p2", "id": "b"}}), calls)

    def test_prompt_switches_before_send(self):
        baton._limit_state["providers"]["opencode-go"] = 9_999_999_999_999
        baton._limit_checked_at = 0.0
        calls = []
        current = {"providerID": "opencode-go", "id": "a"}

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            if path == "/api/experimental/usage/limits":
                return {"go": {"weekly": {"limited": True, "resetsAt": 9_999_999_999_999}}}
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(current)}}
            if path == "/api/model":
                return {"data": [{"providerID": "opencode-go", "id": "a"},
                                 {"providerID": "p2", "id": "b"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                current.update((body or {}).get("model") or {})
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                return {"data": {"id": "msg_1"}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(out["modelSwitched"]["from"], "opencode-go/a")
        self.assertEqual(out["modelSwitched"]["to"], "p2/b")
        self.assertEqual(out["modelSwitched"]["retryAt"], 9_999_999_999_999)
        paths = [path for _, path, _ in calls]
        self.assertIn("/api/session/ses_1/prompt", paths)
        self.assertLess(paths.index("/api/session/ses_1/model"),
                        paths.index("/api/session/ses_1/prompt"))

    def test_prompt_retries_once_when_send_hits_limit(self):
        attempts = []
        current = {"providerID": "p1", "id": "m1"}

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": dict(current)}}
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"},
                                 {"providerID": "p2", "id": "m2"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                current.update((body or {}).get("model") or {})
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                if len(attempts) == 1:
                    raise baton.RelayError(
                        "OpenCode POST /api/session/ses_1/prompt が 429 を返しました: "
                        + WEEKLY, 429)
                return {"data": {"id": "msg_1"}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(out["modelSwitched"]["to"], "p2/m2")
        self.assertEqual(out["itemID"], "msg_1")
        # 失敗したモデルは上限として記録される。
        self.assertTrue(baton.is_model_limited("p1", "m1"))

    def test_prompt_does_not_retry_twice(self):
        attempts = []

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
                attempts.append(1)
                raise baton.RelayError(
                    "OpenCode POST が 429 を返しました: " + WEEKLY, 429)
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError):
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        # 切り替え先が無いので1回だけ試して諦める。
        self.assertEqual(len(attempts), 1)

    def test_non_limit_error_is_not_retried(self):
        attempts = []

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1/prompt":
                attempts.append(1)
                raise baton.RelayError("OpenCode POST が 500 を返しました: boom", 502)
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/session/ses_1/message?limit=1&order=desc":
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError):
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        self.assertEqual(len(attempts), 1)

    def test_create_session_avoids_limited_default(self):
        baton._limit_state["providers"]["opencode-go"] = 9_999_999_999_999
        orig_cfg = baton.load_config
        bodies = []

        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [{"providerID": "opencode-go", "id": "a"},
                                 {"providerID": "p2", "id": "b"}]}
            if path == "/api/config":
                return []
            if path == "/api/session":
                bodies.append(body)
                return {"data": {"id": "ses_new"}}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        try:
            baton.load_config = lambda: {"default_model": "opencode-go/a"}
            with tempfile.TemporaryDirectory() as tmp:
                out = baton.create_session(tmp, "T", None, None)
        finally:
            baton.load_config = orig_cfg
        self.assertEqual(out["id"], "ses_new")
        self.assertEqual(bodies[0]["model"], {"providerID": "p2", "id": "b"})


class ListModelsLimitedTest(unittest.TestCase):
    def setUp(self):
        self.orig_oc = baton.oc_request
        self.orig_state = dict(baton._limit_state)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def test_limited_flag(self):
        baton._limit_state["models"]["p1/m1"] = 9_999_999_999_999

        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1", "name": "M1"},
                                 {"providerID": "p1", "id": "m2", "name": "M2"}]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = baton.list_models()["models"]
        self.assertEqual(out[0].get("limited"), True)
        self.assertNotIn("limited", out[1])


class SessionModelLimitedTest(unittest.TestCase):
    def test_limited_flag(self):
        baton._limit_state["providers"]["p1"] = 9_999_999_999_999
        orig = baton.oc_request
        baton.oc_request = lambda *a, **k: {"data": {
            "id": "ses_1", "model": {"providerID": "p1", "id": "m1"}}}
        try:
            out = baton.session_model("ses_1")
        finally:
            baton.oc_request = orig
            baton._limit_state = {"providers": {}, "models": {}}
        self.assertTrue(out["model"]["limited"])


class FillModelSelectLimitedJsTest(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node is required")
    def test_limited_option_disabled(self):
        import re
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            match = re.compile(
                r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
            ).search(source)
            self.assertIsNotNone(match, name)
            return match.group(0)

        script = fn("modelKey") + fn("modelPriceLabel") + fn("fillModelSelect") + r'''
function el(tag) {
  return { tag, children: [], value: "", textContent: "", label: "", selected: false,
    disabled: false,
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const sel = el("select");
fillModelSelect(sel, [
  { providerID: "p1", id: "m1", name: "M1", limited: true },
  { providerID: "p1", id: "m2", name: "M2" },
], {});
const opts = sel.children[1].children;
if (opts[0].textContent !== "M1 · 無料（上限中）") {
  console.error("limited label failed: " + opts[0].textContent); process.exit(1);
}
if (opts[0].disabled !== true) { console.error("limited not disabled"); process.exit(1); }
if (opts[1].disabled !== false || opts[1].textContent !== "M2 · 無料") {
  console.error("normal option changed"); process.exit(1);
}
console.log("limitedselect OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("limitedselect OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
