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
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class ListModelsTest(unittest.TestCase):
    def setUp(self):
        orig = baton.MODELS_FILE
        tmp = tempfile.TemporaryDirectory()
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, baton, "MODELS_FILE", orig)

    def patch(self, models, config=None):
        orig = baton.oc_request

        def fake(method, path, body=None, timeout=120):
            if path == "/api/config":
                return config if config is not None else []
            if path == "/api/model":
                return {"data": models}
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig)

    def test_mapping_and_skip_invalid(self):
        self.patch([
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p1", "id": "", "name": "bad"},
            {"nope": True},
            {"providerID": "p2", "id": "m2"},
        ])
        out = baton.list_models()
        self.assertEqual(out["models"], [
            {"providerID": "p1", "id": "m1", "name": "M1", "price": 0.0},
            {"providerID": "p2", "id": "m2", "name": "m2", "price": 0.0}
        ])

    def test_reports_avoided_models(self):
        # 一時回避（利用不可・ブロック・認証エラー）のモデルは avoided を付ける。
        self.patch([{"providerID": "p1", "id": "m1"},
                    {"providerID": "p1", "id": "m2"}])
        orig_avoid = dict(baton._avoid_until)
        orig_auth = dict(baton._auth_avoid_until)
        self.addCleanup(setattr, baton, "_avoid_until", orig_avoid)
        self.addCleanup(setattr, baton, "_auth_avoid_until", orig_auth)
        until = int(time.time() * 1000) + 60_000
        baton._avoid_until = {"p1/m1": until}
        baton._auth_avoid_until = {}
        out = baton.list_models()["models"]
        m1 = next(m for m in out if m["id"] == "m1")
        m2 = next(m for m in out if m["id"] == "m2")
        self.assertTrue(m1.get("avoided"))
        self.assertEqual(m1.get("avoidedUntil"), until)
        self.assertNotIn("avoided", m2)
        # 認証回避はプロバイダ全体のモデルに効く。
        baton._avoid_until = {}
        baton._auth_avoid_until = {"p1": until}
        out = baton.list_models()["models"]
        self.assertTrue(all(m.get("avoided") for m in out))

    def test_skip_disabled_and_deprecated(self):
        self.patch([
            {"providerID": "p1", "id": "on", "name": "On", "enabled": True,
             "status": "active"},
            {"providerID": "p1", "id": "off", "name": "Off", "enabled": False,
             "status": "active"},
            {"providerID": "p1", "id": "old", "name": "Old", "enabled": True,
             "status": "deprecated"},
            {"providerID": "p1", "id": "plain", "name": "Plain"},
        ])
        out = baton.list_models()
        self.assertEqual([m["id"] for m in out["models"]], ["on", "plain"])

    def test_skip_config_disabled(self):
        # 設定画面の無効化は /api/config に disabled:true として入る。
        # /api/model 側は enabled:true のままなので、設定を見て除外する。
        self.patch(
            [
                {"providerID": "opencode", "id": "keep", "name": "Keep",
                 "enabled": True, "status": "active"},
                {"providerID": "opencode", "id": "hide", "name": "Hide",
                 "enabled": True, "status": "active"},
            ],
            config=[
                {"type": "document", "info": {"providers": {"opencode": {
                    "models": {"hide": {"disabled": True}}}}}},
                {"type": "directory", "path": "/tmp"},
            ],
        )
        out = baton.list_models()
        self.assertEqual([m["id"] for m in out["models"]], ["keep"])

    def test_config_reenable_wins(self):
        # 後に出たドキュメント（高優先）の disabled:false を優先する。
        self.patch(
            [{"providerID": "p1", "id": "m1", "name": "M1"}],
            config=[
                {"info": {"providers": {"p1": {"models": {"m1": {"disabled": True}}}}}},
                {"info": {"providers": {"p1": {"models": {"m1": {"disabled": False}}}}}},
            ],
        )
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_config_failure_keeps_list(self):
        orig = baton.oc_request

        def fake(method, path, body=None, timeout=120):
            if path == "/api/config":
                raise baton.RelayError("boom", 500)
            return {"data": [{"providerID": "p1", "id": "m1", "name": "M1"}]}
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig)
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def write_allow(self, value):
        baton.MODELS_FILE.write_text(json.dumps(value), encoding="utf-8")

    def test_allowlist(self):
        self.patch([
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p1", "id": "m2", "name": "M2"},
            {"providerID": "p2", "id": "m3", "name": "M3"},
        ])
        self.write_allow({"allow": ["p1/m2", "p2/m3", "p9/missing"]})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]],
                         ["m2", "m3"])

    def test_allowlist_plain_list(self):
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1"}])
        self.write_allow(["p1/m1"])
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_allowlist_empty_means_all(self):
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1"}])
        self.write_allow({"allow": []})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_allowlist_broken_means_all(self):
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1"}])
        baton.MODELS_FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual([m["id"] for m in baton.list_models()["models"]], ["m1"])

    def test_price_sort_cheap_first(self):
        # コスパ順（価格の安い順、無料を含む）。価格は入力+出力の合計。
        self.patch([
            {"providerID": "p1", "id": "dear", "name": "Dear",
             "cost": [{"input": 1.0, "output": 5.0}]},
            {"providerID": "p1", "id": "cheap", "name": "Cheap",
             "cost": [{"input": 0.1, "output": 0.2}]},
            {"providerID": "p2", "id": "free", "name": "Free", "cost": []},
        ])
        out = baton.list_models()["models"]
        self.assertEqual([m["id"] for m in out], ["free", "cheap", "dear"])
        self.assertEqual([m["price"] for m in out], [0.0, 0.3, 6.0])

    def test_price_uses_first_tier(self):
        # コンテキスト長で価格が変わるモデルは先頭（標準）のティアを使う。
        self.patch([{"providerID": "p1", "id": "m1", "name": "M1",
                     "cost": [{"input": 1, "output": 5},
                              {"tier": {"type": "context", "size": 272000},
                               "input": 2, "output": 7.5}]}])
        self.assertEqual(baton.list_models()["models"][0]["price"], 6.0)

    def test_price_tie_uses_allow_order(self):
        self.patch([
            {"providerID": "p1", "id": "a", "name": "A"},
            {"providerID": "p2", "id": "b", "name": "B"},
            {"providerID": "p3", "id": "c", "name": "C"},
        ])
        # 許可リストは集合で返るため、記載順を取りに行く（順位が安定する）。
        self.write_allow({"allow": ["p3/c", "p1/a", "p2/b"]})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]],
                         ["c", "a", "b"])

    def test_price_beats_allow_order(self):
        self.patch([
            {"providerID": "p1", "id": "dear", "name": "Dear",
             "cost": [{"input": 2, "output": 2}]},
            {"providerID": "p2", "id": "cheap", "name": "Cheap",
             "cost": [{"input": 0.1, "output": 0.1}]},
        ])
        self.write_allow({"allow": ["p1/dear", "p2/cheap"]})
        self.assertEqual([m["id"] for m in baton.list_models()["models"]],
                         ["cheap", "dear"])


class LastUserMessageTest(unittest.TestCase):
    def patch(self, pages):
        calls = []
        def fake(method, path, body=None, timeout=120):
            calls.append(path)
            page = pages[min(len(calls) - 1, len(pages) - 1)]
            return page
        orig = baton.oc_request
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig)
        return calls

    def test_newest_user(self):
        self.patch([{"data": [
            {"type": "assistant", "id": "msg_a"},
            {"type": "user", "id": "msg_u"},
        ]}])
        self.assertEqual(baton.last_user_message_id("ses_1"), "msg_u")

    def test_pages_until_user(self):
        calls = self.patch([
            {"data": [{"type": "assistant", "id": "msg_a"}], "cursor": {"next": "c1"}},
            {"data": [{"type": "user", "id": "msg_u"}]},
        ])
        self.assertEqual(baton.last_user_message_id("ses_1"), "msg_u")
        self.assertEqual(len(calls), 2)

    def test_missing(self):
        self.patch([{"data": []}])
        self.assertIsNone(baton.last_user_message_id("ses_1"))


class SessionModelTest(unittest.TestCase):
    def test_extract(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": {
            "id": "ses_1", "agent": "build",
            "model": {"providerID": "p1", "id": "m1", "variant": "default"}}}
        try:
            out = baton.session_model("ses_1")
        finally:
            baton.oc_request = orig
        self.assertEqual(out["model"]["id"], "m1")
        self.assertEqual(out["agent"], "build")


class SwitchModelTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_switch_posts_ref(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {}}
        baton.oc_request = fake
        try:
            out = self.handler().switch_session_model(
                "ses_1", {"providerID": "p1", "id": "m1"})
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_1",
                              "model": {"providerID": "p1", "id": "m1"}})
        self.assertEqual(calls[0][1], "/api/session/ses_1/model")
        self.assertEqual(calls[0][2], {"model": {"providerID": "p1", "id": "m1"}})

    def test_switch_missing(self):
        with self.assertRaises(baton.RelayError):
            self.handler().switch_session_model("ses_1", {"providerID": "p1"})

    def test_switch_bad_session(self):
        with self.assertRaises(baton.RelayError):
            self.handler().switch_session_model("bad id", {"providerID": "p1", "id": "m1"})


class ForkTest(unittest.TestCase):
    def setUp(self):
        orig = baton.active_sessions
        baton.active_sessions = lambda: set()
        self.addCleanup(setattr, baton, "active_sessions", orig)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def fake_calls(self):
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"id": "ses_2"}}
        orig = baton.oc_request
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig)
        return calls

    def test_fork(self):
        calls = self.fake_calls()
        out = self.handler().fork_session("ses_1", None)
        self.assertEqual(out, {"sessionID": "ses_2", "trimmed": False})
        self.assertEqual(calls[0][1], "/api/session/ses_1/fork")
        self.assertEqual(calls[0][2], {})

    def test_fork_running_trims_to_last_completed(self):
        baton.active_sessions = lambda: {"ses_1"}
        orig = baton.last_user_message_id
        baton.last_user_message_id = lambda sid: "msg_c"
        self.addCleanup(setattr, baton, "last_user_message_id", orig)
        calls = self.fake_calls()
        out = self.handler().fork_session("ses_1", None)
        self.assertEqual(out, {"sessionID": "ses_2", "trimmed": True})
        self.assertEqual(calls[0][2], {"before": "msg_c"})

    def test_fork_running_without_user_message(self):
        baton.active_sessions = lambda: {"ses_1"}
        orig = baton.last_user_message_id
        baton.last_user_message_id = lambda sid: None
        self.addCleanup(setattr, baton, "last_user_message_id", orig)
        calls = self.fake_calls()
        out = self.handler().fork_session("ses_1", None)
        self.assertEqual(out, {"sessionID": "ses_2", "trimmed": False})
        self.assertEqual(calls[0][2], {})

    def test_fork_running_empty_is_rejected(self):
        baton.active_sessions = lambda: {"ses_1"}
        orig = baton.last_user_message_id
        baton.last_user_message_id = lambda sid: "msg_u"
        self.addCleanup(setattr, baton, "last_user_message_id", orig)
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            if path.endswith("/fork"):
                return {"data": {"id": "ses_2"}}
            if path.endswith("/inbox"):
                return {"data": []}
            if "/message?limit=1" in path:
                return {"data": []}
            if method == "DELETE" and path == "/api/session/ses_2":
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")
        orig_oc = baton.oc_request
        baton.oc_request = fake
        self.addCleanup(setattr, baton, "oc_request", orig_oc)
        with self.assertRaises(baton.RelayError) as ctx:
            self.handler().fork_session("ses_1", None)
        self.assertEqual(ctx.exception.status, 409)
        self.assertIn(("DELETE", "/api/session/ses_2", None), calls)

    def test_fork_running_keeps_explicit_before(self):
        baton.active_sessions = lambda: {"ses_1"}
        orig = baton.last_user_message_id
        baton.last_user_message_id = lambda sid: (_ for _ in ()).throw(
            AssertionError("should not inspect messages"))
        self.addCleanup(setattr, baton, "last_user_message_id", orig)
        calls = self.fake_calls()
        handler = self.handler()
        out = handler.fork_session("ses_1", "msg_b")
        self.assertEqual(out, {"sessionID": "ses_2", "trimmed": False})
        self.assertEqual(calls[0][2], {"before": "msg_b"})

    def test_fork_no_id(self):
        orig = baton.oc_request
        baton.oc_request = lambda *a, **k: {"data": {}}
        try:
            with self.assertRaises(baton.RelayError):
                self.handler().fork_session("ses_1", None)
        finally:
            baton.oc_request = orig


class ModelSelectJsTest(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node is required")
    def test_placeholder_when_current_missing(self):
        import re
        import shutil
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            pattern = re.compile(r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
            match = pattern.search(source)
            self.assertIsNotNone(match, name)
            return match.group(0)

        script = fn("modelKey") + fn("modelPriceLabel") + fn("fillModelSelect") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function el(tag) {
  return { tag, children: [], value: "", textContent: "", label: "", selected: false,
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const sel = el("select");
fillModelSelect(sel, [{ providerID: "p1", id: "m1", name: "M1" }], {});
check("head", [sel.children[0].tag, sel.children[0].value, sel.children[0].textContent], ["option", "", "モデル"]);
check("group", sel.children[1].label, "p1");
check("opt", [sel.children[1].children[0].value, sel.children[1].children[0].textContent], ["p1/m1", "M1 · 無料"]);
check("none-selected", sel.children[1].children[0].selected, false);
const sel2 = el("select");
fillModelSelect(sel2, [{ providerID: "p1", id: "m1", name: "M1" }], { providerID: "p1", id: "m1" });
check("current-selected", sel2.children[1].children[0].selected, true);
// current model outside the list is shown in the placeholder
const sel4 = el("select");
fillModelSelect(sel4, [{ providerID: "p1", id: "m1", name: "M1" }],
  { providerID: "p2", id: "m9" });
check("missing-current-hint", sel4.children[0].textContent, "モデル（現在: p2/m9）");
check("missing-current-selected", sel4.children[1].children[0].selected, false);
// no selectable models
const sel5 = el("select");
fillModelSelect(sel5, [], {});
check("empty-hint", sel5.children[0].textContent, "選択できるモデルがありません");
const sel6 = el("select");
fillModelSelect(sel6, [], { providerID: "p2", id: "m9" });
check("empty-current-hint", sel6.children[0].textContent, "モデル（現在: p2/m9）");
// interleaved providers still get one section each, first-appearance order
const sel3 = el("select");
fillModelSelect(sel3, [
  { providerID: "a", id: "a1", name: "A1" },
  { providerID: "b", id: "b1", name: "B1" },
  { providerID: "a", id: "a2", name: "A2" },
  { providerID: "b", id: "b2", name: "B2" },
], {});
check("dedupe-groups", sel3.children.slice(1).map((g) => g.label), ["a", "b"]);
check("dedupe-a", sel3.children[1].children.map((o) => o.value), ["a/a1", "a/a2"]);
check("dedupe-b", sel3.children[2].children.map((o) => o.value), ["b/b1", "b/b2"]);
console.log("modelselect OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("modelselect OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
