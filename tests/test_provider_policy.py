"""セッションごとのプロバイダー方針（provider-policy）を検証する。

- 保存・読み取り・検証（GET/PATCH /sessions/{id}/provider-policy）
- auto / provider-fixed / model-fixed の判定
- 固定されているあいだは、上限・ブロック・廃止に当たっても
  別プロバイダーへ自動で逃げないこと（設計 §7）
- 明示的なモデル切替でも方針の外へ出ないこと
"""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "baton_provider_policy", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_provider_policy", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton.PROMPT_IDS.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

try:
    from test_send_integrity import FakeOC, LIMIT_TEXT  # noqa: F401
except ImportError:  # 単体実行（python3 -m unittest tests.xxx）のとき
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_send_integrity import FakeOC, LIMIT_TEXT  # noqa: F401

def _key(model):
    return f"{model['providerID']}/{model['id']}"


SID = "ses_policy"
FIXED = {"mode": "provider-fixed", "providerId": "p2"}
MODEL_FIXED = {"mode": "model-fixed", "providerId": "p2", "modelId": "m2"}


class PolicyTestBase(unittest.TestCase):
    def setUp(self):
        os.environ.pop("BATON_DB_HOST", None)
        baton.ROUTING_PERSIST = False
        baton._limit_state = {"providers": {}, "models": {}}
        baton._avoid_until = {}
        baton.AUTO_RETURN.clear()
        baton.PROMPT_IDS.clear()
        self.tmp = tempfile.TemporaryDirectory(prefix="baton-policy-")
        self.addCleanup(self.tmp.cleanup)
        self.original_file = baton.PROVIDER_POLICY_FILE
        baton.PROVIDER_POLICY_FILE = Path(self.tmp.name) / "provider-policies.json"
        self.addCleanup(setattr, baton, "PROVIDER_POLICY_FILE", self.original_file)
        self.original_oc = baton.oc_request
        self.addCleanup(setattr, baton, "oc_request", self.original_oc)
        self.oc = FakeOC(messages={}, active=[])
        baton.oc_request = self.oc
        self.addCleanup(baton.AUTO_RETURN.clear)
        self.addCleanup(baton.PROMPT_IDS.clear)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory=self.tmp.name)
        return handler

    def current(self):
        model = self.oc.current_model
        return f"{model['providerID']}/{model['id']}"


class PolicyStoreTest(PolicyTestBase):
    def test_default_is_auto(self):
        self.assertEqual({"mode": "auto"}, baton.provider_policy(SID))
        self.assertEqual({"mode": "auto"}, baton.provider_policy("ses_unknown"))

    def test_save_and_reload(self):
        saved = baton.provider_policy_save(SID, FIXED)
        self.assertEqual("provider-fixed", saved["mode"])
        self.assertIn("updatedAt", saved)
        # 別の読み手（ファイルから取り直し）でも同じ
        self.assertEqual("p2", baton.provider_policy(SID)["providerId"])
        # 別セッションには影響しない
        self.assertEqual({"mode": "auto"}, baton.provider_policy("ses_other"))
        # auto を保存すると解除される
        baton.provider_policy_save(SID, {"mode": "auto"})
        self.assertEqual({"mode": "auto"}, baton.provider_policy(SID))

    def test_validation(self):
        self.assertEqual({"mode": "auto"},
                         baton.validate_provider_policy({"mode": "auto"}))
        self.assertEqual({"mode": "auto"}, baton.validate_provider_policy({}))
        self.assertEqual(FIXED, baton.validate_provider_policy(
            {"mode": "provider-fixed", "providerId": " p2 ",
             "modelId": None}))
        with self.assertRaises(baton.RelayError):
            baton.validate_provider_policy({"mode": "half-fixed"})
        with self.assertRaises(baton.RelayError):
            baton.validate_provider_policy({"mode": "provider-fixed"})
        with self.assertRaises(baton.RelayError):
            baton.validate_provider_policy({"mode": "model-fixed",
                                            "providerId": "p2"})

    def test_unreadable_store_falls_back_to_auto(self):
        """方針が読めなくても送信は止めない（読めなければ自動選択に戻す）。"""
        with mock.patch.object(baton, "provider_policies_load",
                               side_effect=baton.RelayError("DB が無い", 503)):
            self.assertEqual({"mode": "auto"}, baton.provider_policy(SID))
            self.assertIsNone(baton._preset_model_switch(SID))

    def test_bad_session_id_is_rejected(self):
        with self.assertRaises(baton.RelayError) as caught:
            baton.provider_policy_save("nope", FIXED)
        self.assertEqual(400, caught.exception.status)


class PolicyAllowsTest(PolicyTestBase):
    def test_auto_allows_everything(self):
        self.assertTrue(baton.policy_allows({"mode": "auto"}, "go", "m1"))

    def test_provider_fixed_allows_only_that_provider(self):
        self.assertTrue(baton.policy_allows(FIXED, "p2", "m2"))
        self.assertTrue(baton.policy_allows(FIXED, "p2", "m9"))
        self.assertFalse(baton.policy_allows(FIXED, "go", "m1"))

    def test_model_fixed_allows_only_that_model(self):
        self.assertTrue(baton.policy_allows(MODEL_FIXED, "p2", "m2"))
        self.assertFalse(baton.policy_allows(MODEL_FIXED, "p2", "m9"))
        self.assertFalse(baton.policy_allows(MODEL_FIXED, "go", "m1"))


class FallbackModelTest(PolicyTestBase):
    def test_candidates_respect_policy(self):
        # 方針がなければ従来どおり（安い順に go/m1）
        self.assertEqual("go/m1", _key(baton.fallback_model(exclude="x/y")))
        # モデル固定はそのモデルだけ
        baton.provider_policy_save(SID, MODEL_FIXED)
        alt = baton.fallback_model(exclude="go/m1", session_id=SID)
        self.assertEqual({"providerID": "p2", "id": "m2"},
                         {k: alt[k] for k in ("providerID", "id")})
        # 固定モデル自身を外すと候補は尽きる（= 逃げない）
        self.assertIsNone(
            baton.fallback_model(exclude="p2/m2", session_id=SID))
        # プロバイダー固定はそのプロバイダ内だけで探す
        baton.provider_policy_save(SID, FIXED)
        alt = baton.fallback_model(exclude="go/m1", session_id=SID)
        self.assertEqual("p2", alt["providerID"])
        # 別セッションには影響しない
        self.assertEqual("go/m1", _key(baton.fallback_model(
            exclude="x/y", session_id="ses_other")))


class PresetSwitchTest(PolicyTestBase):
    def test_auto_keeps_existing_behaviour(self):
        self.assertIsNone(baton._preset_model_switch(SID))
        self.assertEqual("go/m1", self.current())

    def test_provider_fixed_pins_before_send(self):
        baton.provider_policy_save(SID, FIXED)
        switched = baton._preset_model_switch(SID)
        self.assertIsNotNone(switched)
        self.assertEqual("policy", switched["reason"])
        self.assertEqual("p2/m2", switched["to"])
        self.assertEqual("p2/m2", self.current())
        # 既に合っていれば何もしない
        self.assertIsNone(baton._preset_model_switch(SID))

    def test_model_fixed_pins_before_send(self):
        baton.provider_policy_save(SID, MODEL_FIXED)
        switched = baton._preset_model_switch(SID)
        self.assertEqual("p2/m2", switched["to"])
        self.assertIsNone(baton._preset_model_switch(SID))

    def test_fixed_provider_without_usable_model_stops_send(self):
        # 存在しないプロバイダーを直接保存（API では404になるが、壊れた
        # 設定が残っていても送信時に必ず止まるようにする）。
        baton.provider_policy_save(
            SID, {"mode": "provider-fixed", "providerId": "ghost"})
        with self.assertRaises(baton.RelayError) as caught:
            baton._preset_model_switch(SID)
        # 503 にすると送信待ちへ預けられるので 409（方針を直すまで送らない）
        self.assertEqual(409, caught.exception.status)
        # 他のプロバイダへは逃げていない
        self.assertEqual("go/m1", self.current())

    def test_preferred_routing_is_skipped_when_fixed(self):
        with mock.patch.object(baton, "routing_preferred",
                               return_value=["p2/m2"]), \
                mock.patch.object(baton, "_switch_to_routing_preferred",
                                  return_value={"to": "p2/m2"}) as preferred:
            baton.switch_if_preferred(SID)
            self.assertTrue(preferred.called, "auto のときは寄せる")
            preferred.reset_mock()
            baton.provider_policy_save(SID, FIXED)
            baton.switch_if_preferred(SID)
            self.assertFalse(preferred.called, "固定中は寄せない")


class RetryTest(PolicyTestBase):
    def test_limit_retry_does_not_leave_fixed_model(self):
        """上限に当たっても、方針のモデルから別プロバイダーへ逃げない。"""
        baton.provider_policy_save(SID, MODEL_FIXED)
        oc = FakeOC(messages={}, active=[],
                    prompt_results=[baton.RelayError(LIMIT_TEXT, 429)])
        oc.current_model = {"providerID": "p2", "id": "m2"}  # 方針どおりの状態
        baton.oc_request = oc
        handler = self.handler()
        with self.assertRaises(baton.RelayError) as caught:
            handler.prompt({"text": "調べて", "sessionID": SID})
        self.assertEqual(429, caught.exception.status)
        # 代替を探しても方針の外へは出ない（モデルを1つも替えていない）
        self.assertEqual([], oc.switches)

    def test_auto_mode_still_escapes_on_limit(self):
        """方針が auto なら従来どおり、上限モデルから代替へ替えて再送する。"""
        oc = FakeOC(messages={}, active=[],
                    prompt_results=[baton.RelayError(LIMIT_TEXT, 429)])
        baton.oc_request = oc
        handler = self.handler()
        result = handler.prompt({"text": "調べて", "sessionID": SID})
        self.assertEqual(SID, result["sessionID"])
        self.assertEqual([{"providerID": "p2", "id": "m2"}], oc.switches)
        self.assertEqual("p2/m2", f"{oc.current_model['providerID']}"
                                 f"/{oc.current_model['id']}")


class ApiTest(PolicyTestBase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
        self.server.directory = self.tmp.name
        self.server.token = ""
        self.server.require_email = ""
        self.server.oidc = None
        self.server.cors = []
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def call(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, {"error": raw}

    def test_get_patch_roundtrip(self):
        path = f"/sessions/{SID}/provider-policy"
        status, payload = self.call("GET", path)
        self.assertEqual(200, status, payload)
        self.assertEqual({"mode": "auto"}, payload["policy"])

        status, payload = self.call("PATCH", path, FIXED)
        self.assertEqual(200, status, payload)
        self.assertEqual("provider-fixed", payload["policy"]["mode"])

        status, payload = self.call("GET", path)
        self.assertEqual("p2", payload["policy"]["providerId"])

        # 解除
        status, payload = self.call("PATCH", path, {"mode": "auto"})
        self.assertEqual(200, status, payload)
        status, payload = self.call("GET", path)
        self.assertEqual({"mode": "auto"}, payload["policy"])

    def test_validation_errors(self):
        path = f"/sessions/{SID}/provider-policy"
        status, _payload = self.call("PATCH", path, {"mode": "wrong"})
        self.assertEqual(400, status)
        # model-fixed には modelId が要る
        status, _payload = self.call(
            "PATCH", path, {"mode": "model-fixed", "providerId": "p2"})
        self.assertEqual(400, status)
        status, _payload = self.call("PATCH", path, {"mode": "provider-fixed"})
        self.assertEqual(400, status)

    def test_unknown_model_is_rejected(self):
        path = f"/sessions/{SID}/provider-policy"
        status, payload = self.call(
            "PATCH", path, {"mode": "provider-fixed", "providerId": "ghost"})
        self.assertEqual(404, status, payload)
        status, payload = self.call(
            "PATCH", path, {"mode": "model-fixed", "providerId": "p2",
                            "modelId": "ghost-model"})
        self.assertEqual(404, status, payload)
        # 保存されていない
        status, payload = self.call("GET", path)
        self.assertEqual({"mode": "auto"}, payload["policy"])

    def test_manual_model_switch_cannot_leave_policy(self):
        baton.provider_policy_save(SID, FIXED)
        status, payload = self.call(
            "POST", f"/sessions/{SID}/model",
            {"providerID": "go", "id": "m1"})
        self.assertEqual(409, status, payload)
        # 方針内なら通る
        status, payload = self.call(
            "POST", f"/sessions/{SID}/model",
            {"providerID": "p2", "id": "m2"})
        self.assertEqual(200, status, payload)

    def test_unknown_session_is_rejected(self):
        status, _payload = self.call("GET", "/sessions/bad-id/provider-policy")
        self.assertEqual(404, status)


if __name__ == "__main__":
    unittest.main()
