import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_precheck_mod", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_precheck_mod", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

SID = "ses_precheck000000000000000000000"
OTHER = "ses_other00000000000000000000000"


def session_payload(model=("p1", "m1")):
    return {"data": {"id": SID, "agent": "build",
                     "model": {"providerID": model[0], "id": model[1]}}}


class PrecheckModelCacheTest(unittest.TestCase):
    def setUp(self):
        baton._PRECHECK_SCOPE.cache = {}  # prompt と同じ状態にする
        baton._limit_state = {"providers": {}, "models": {}}
        baton._limit_checked_at = 0.0
        self.original = baton.oc_request
        self.calls = []
        self.model = ("p1", "m1")

    def tearDown(self):
        baton.oc_request = self.original
        baton._PRECHECK_SCOPE.cache = None

    def use_backend(self):
        def fake(method, path, body=None, timeout=120.0):
            self.calls.append(path)
            if path.startswith("/api/session/"):
                if "/message" in path:
                    return {"data": []}
                if path.endswith("/model"):
                    return {"data": {}}
                return session_payload(self.model)
            if path == "/api/experimental/usage/limits":
                return {"data": {}}
            if path.startswith("/api/model"):
                return {"data": []}
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake

    def session_gets(self):
        return [c for c in self.calls if c.startswith("/api/session/")
                and "/model" not in c and "/message" not in c]

    def test_same_session_is_fetched_once_within_scope(self):
        self.use_backend()
        first = baton.precheck_session_model(SID)
        second = baton.precheck_session_model(SID)
        self.assertEqual(first, second)
        self.assertEqual(len(self.session_gets()), 1)  # 2回目は取り直さない

    def test_other_session_is_fetched(self):
        self.use_backend()
        baton.precheck_session_model(SID)
        baton.precheck_session_model(OTHER)
        self.assertEqual(len(self.session_gets()), 2)

    def test_expired_entry_is_refetched(self):
        self.use_backend()
        baton.precheck_session_model(SID)
        at, value = baton._PRECHECK_SCOPE.cache[SID]
        baton._PRECHECK_SCOPE.cache[SID] = (at - baton.PRECHECK_MODEL_TTL - 1.0, value)
        baton.precheck_session_model(SID)
        self.assertEqual(len(self.session_gets()), 2)

    def test_switch_invalidates_cache(self):
        self.use_backend()
        baton.precheck_session_model(SID)
        baton.switch_session_model(SID, "p2", "m2")
        baton.precheck_session_model(SID)
        self.assertEqual(len(self.session_gets()), 2)  # 替えたあとは取り直す

    def test_error_is_not_cached(self):
        state = {"fail": True}

        def fake(method, path, body=None, timeout=120.0):
            self.calls.append(path)
            if state["fail"] and path.startswith(f"/api/session/{SID}"):
                raise baton.RelayError("backend down", 503)
            if path == "/api/experimental/usage/limits":
                return {"data": {}}
            return session_payload(self.model)

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError):
            baton.precheck_session_model(SID)
        state["fail"] = False
        value = baton.precheck_session_model(SID)
        self.assertEqual(value["model"]["id"], "m1")  # 失敗は覚えない

    def test_no_scope_reads_every_time(self):
        # prompt の外では従来どおり毎回取る（ほかの経路の挙動を変えない）
        baton._PRECHECK_SCOPE.cache = None
        self.use_backend()
        baton.precheck_session_model(SID)
        baton.precheck_session_model(SID)
        self.assertEqual(len(self.session_gets()), 2)

    def test_send_flow_reads_session_once(self):
        # 上限チェック→ブロック確認→自動復帰 の一連の調査で、現在モデルの
        # 取得は1回になる（scope は prompt が開く。テストでは setUp で開く）。
        self.use_backend()
        baton.precheck_session_model(SID)
        baton.switch_if_blocked(SID)
        baton.switch_if_limited(SID)
        baton.maybe_return_model(SID)
        self.assertEqual(len(self.session_gets()), 1)


if __name__ == "__main__":
    unittest.main()
