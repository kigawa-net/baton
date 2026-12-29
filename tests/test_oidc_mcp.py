"""リモートMCP の OAuth（Authorization: Bearer の OIDC アクセストークン）を検証する。

署名検証そのものは test_oidc.py の実トークンで確認する。このテストは
JWT の検証を差し替えて、クライアントの許可（azp / aud）と authorized() への
配線、保護リソースメタデータを確認する。
"""
import importlib.machinery
import importlib.util
import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_oidc_mcp", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_oidc_mcp", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

try:
    from test_oidc import ISSUER, JWKS, TOKEN
except ImportError:  # 単体実行（python3 -m unittest tests.xxx）のとき
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_oidc import ISSUER, JWKS, TOKEN

METADATA = {"jwks_uri": "https://idp.example/jwks"}


def make_oidc(**overrides):
    raw = {
        "issuer": ISSUER,
        "client_id": "baton",
        "client_secret": "s3cret",
    }
    raw.update(overrides)
    return baton.normalize_oidc_config(raw)


def claims(**overrides):
    base = {
        "iss": ISSUER, "sub": "user1", "exp": int(time.time()) + 600,
        "iat": int(time.time()) - 10, "email": "user@example.com",
        "email_verified": True,
    }
    base.update(overrides)
    return base


class AccessTokenTest(unittest.TestCase):
    """oidc_verify_access_token のクライアント許可（azp / aud）。"""

    def test_azp_of_mcp_client(self):
        oidc = make_oidc(mcp_client_id="baton-mcp")
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(azp="baton-mcp", aud=["account"])):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["azp"], "baton-mcp")

    def test_azp_of_dcr_client_without_mcp_client_id(self):
        # mcp_client_id が無いときは realm 内のクライアント（DCR で作られた動的クライアントを含む）を通す
        oidc = make_oidc()
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(azp="9d1f-mcp-uuid", aud=["account"])):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["azp"], "9d1f-mcp-uuid")

    def test_rejected_without_azp_and_matching_aud(self):
        # azp が無く aud にも自分の client が無いトークンは拒否
        oidc = make_oidc()
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(aud=["account"])):
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)

    def test_mcp_audience_derived_from_redirect_url(self):
        # redirect_url の origin + /mcp を aud に要求する（RFC 8707 の resource URL バインド）
        oidc = make_oidc(redirect_url="https://baton.kigawa.net/auth/callback")
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="9d1f-mcp-uuid", aud=["account"])):
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="9d1f-mcp-uuid", aud="https://baton.kigawa.net/mcp")):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["azp"], "9d1f-mcp-uuid")
        # CIMD の URL 形 azp でも aud が一致すれば通す
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="https://claude.ai/oauth/mcp-oauth-client-metadata",
                                                   aud=["other", "https://baton.kigawa.net/mcp"])):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["email"], "user@example.com")

    def test_mcp_client_id_still_restricts_clients_with_audience(self):
        # audience が一致しても mcp_client_id のクライアント制限は維持する
        oidc = make_oidc(
            redirect_url="https://baton.kigawa.net/auth/callback",
            mcp_client_id="baton-mcp",
        )
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="other-app", aud="https://baton.kigawa.net/mcp")):
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="baton-mcp", aud="https://baton.kigawa.net/mcp")):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["azp"], "baton-mcp")

    def test_explicit_mcp_audience_overrides_redirect_url(self):
        oidc = make_oidc(
            redirect_url="https://baton.kigawa.net/auth/callback",
            mcp_audience="https://mcp.example/mcp",
        )
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="client", aud="https://baton.kigawa.net/mcp")):
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               return_value=claims(azp="client", aud="https://mcp.example/mcp")):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["azp"], "client")

    def test_azp_of_other_client_strict_when_mcp_client_id_set(self):
        oidc = make_oidc(mcp_client_id="baton-mcp")
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(azp="other-app", aud=["account"])):
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)

    def test_aud_with_own_client(self):
        # aud に oidc.client_id が入っていれば azp が無くてもよい
        oidc = make_oidc()
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(aud="baton")):
            got = baton.oidc_verify_access_token(oidc, "x.y.z", METADATA)
        self.assertEqual(got["aud"], "baton")

    def test_real_signature_with_fixture_token(self):
        # test_oidc の実署名トークン（aud=baton）で署名込みの経路を確認する
        oidc = make_oidc()
        with mock.patch.object(baton, "oidc_metadata", return_value=METADATA), \
                mock.patch.object(baton, "oidc_http_json", return_value=JWKS):
            got = baton.oidc_verify_access_token(oidc, TOKEN, METADATA)
        self.assertEqual(got["aud"], "baton")
        self.assertEqual(got["email"].lower(), "user@example.com")
        # id_token の検証は従来どおり nonce / audience を見る
        with mock.patch.object(baton, "oidc_metadata", return_value=METADATA), \
                mock.patch.object(baton, "oidc_http_json", return_value=JWKS):
            got = baton.oidc_verify_id_token(oidc, TOKEN, "abc", METADATA)
            self.assertEqual(got["sub"], "user1")
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_id_token(oidc, TOKEN, "wrong", METADATA)

    def test_normalize_mcp_client_id(self):
        oidc = make_oidc(mcp_client_id="baton-mcp")
        self.assertEqual(oidc["mcp_client_id"], "baton-mcp")
        self.assertEqual(make_oidc()["mcp_client_id"], "")
        with self.assertRaises(baton.RelayError):
            make_oidc(mcp_client_id="bad client!")


class BearerWiringTest(unittest.TestCase):
    def handler(self, token="", email="", oidc=None, headers=None):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(token=token, require_email=email, oidc=oidc)
        handler.headers = headers or {}
        handler.path = "/mcp"
        return handler

    def bearer(self, token_value):
        return {"Authorization": "Bearer " + token_value}

    def test_valid_bearer_passes(self):
        oidc = make_oidc(mcp_client_id="baton-mcp")
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(azp="baton-mcp", aud=["account"])), \
                mock.patch.object(baton, "oidc_metadata", return_value=METADATA):
            self.assertTrue(self.handler(oidc=oidc, headers=self.bearer("t")).authorized(""))

    def test_invalid_bearer_fails(self):
        oidc = make_oidc(mcp_client_id="baton-mcp")
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               side_effect=baton.RelayError("署名を確認できません", 401)), \
                mock.patch.object(baton, "oidc_metadata", return_value=METADATA):
            self.assertFalse(self.handler(oidc=oidc, headers=self.bearer("bad")).authorized(""))

    def test_static_token_still_works(self):
        oidc = make_oidc(mcp_client_id="baton-mcp")
        handler = self.handler(token="t", oidc=oidc, headers={"X-Prompt-Token": "t"})
        self.assertTrue(handler.authorized(""))
        # 静的トークンが不一致のまま、無効な Bearer も 401
        handler = self.handler(token="t", oidc=oidc, headers={"X-Prompt-Token": "nope"})
        with mock.patch.object(baton, "_oidc_jwt_claims",
                               side_effect=baton.RelayError("nope", 401)):
            self.assertFalse(handler.authorized(""))

    def test_require_email_from_userinfo(self):
        oidc = make_oidc()
        # アクセストークンに email が無いときは userinfo で取り直す
        claims_no_email = claims(email="", aud="baton")
        handler = self.handler(email="user@example.com", oidc=oidc, headers=self.bearer("t"))
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims_no_email), \
                mock.patch.object(baton, "oidc_metadata", return_value=METADATA), \
                mock.patch.object(baton, "oidc_userinfo", return_value={"email": "user@example.com"}):
            self.assertTrue(handler.authorized(""))
        handler = self.handler(email="other@example.com", oidc=oidc, headers=self.bearer("t"))
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims_no_email), \
                mock.patch.object(baton, "oidc_metadata", return_value=METADATA), \
                mock.patch.object(baton, "oidc_userinfo", return_value={"email": "user@example.com"}):
            self.assertFalse(handler.authorized(""))

    def test_allowed_emails_apply(self):
        oidc = make_oidc(allowed_emails="admin@example.com")
        handler = self.handler(oidc=oidc, headers=self.bearer("t"))
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(email="user@example.com", aud="baton")), \
                mock.patch.object(baton, "oidc_metadata", return_value=METADATA):
            self.assertFalse(handler.authorized(""))
        with mock.patch.object(baton, "_oidc_jwt_claims", return_value=claims(email="admin@example.com", aud="baton")), \
                mock.patch.object(baton, "oidc_metadata", return_value=METADATA):
            self.assertTrue(handler.authorized(""))

    def test_no_oidc_ignores_bearer(self):
        handler = self.handler(token="t", headers=self.bearer("whatever"))
        self.assertFalse(handler.authorized(""))

    def test_session_cookie_still_works(self):
        oidc = make_oidc()
        cookie = "baton_session=" + baton.make_oidc_session(oidc, {"sub": "u"})
        handler = self.handler(oidc=oidc, headers={"Cookie": cookie})
        self.assertTrue(handler.authorized(""))


class WellKnownTest(unittest.TestCase):
    def handler(self, oidc):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(token="", require_email="", oidc=oidc, cors=[])
        handler.headers = {"Host": "baton.kigawa.net", "X-Forwarded-Proto": "https"}
        handler.path = "/mcp"
        handler.command = "GET"
        return handler

    def test_metadata_payload(self):
        handler = self.handler(make_oidc())
        captured = {}
        with mock.patch.object(handler, "send_payload",
                               side_effect=lambda status, payload, *a, **k: captured.update(
                                   {"status": status, "payload": payload})):
            handler.oauth_protected_resource_route("/.well-known/oauth-protected-resource")
        self.assertEqual(captured["status"], 200)
        payload = captured["payload"]
        self.assertEqual(payload["resource"], "https://baton.kigawa.net/mcp")
        self.assertEqual(payload["authorization_servers"], [ISSUER])
        self.assertIn("openid", payload["scopes_supported"])
        self.assertIn("header", payload["bearer_methods_supported"])
        # /mcp 付きのパス挿入形も同じ内容
        with mock.patch.object(handler, "send_payload",
                               side_effect=lambda status, payload, *a, **k: captured.update(
                                   {"status": status, "payload": payload})):
            handler.oauth_protected_resource_route("/.well-known/oauth-protected-resource/mcp")
        self.assertEqual(captured["status"], 200)

    def test_without_oidc_404(self):
        handler = self.handler(None)
        captured = {}
        with mock.patch.object(handler, "send_payload",
                               side_effect=lambda status, payload, *a, **k: captured.update(
                                   {"status": status})):
            handler.oauth_protected_resource_route("/.well-known/oauth-protected-resource")
        self.assertEqual(captured["status"], 404)

    def test_source_wiring(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")
        for snippet in (
            "oauth_protected_resource_route",
            "oauth-protected-resource/mcp",
            "WWW-Authenticate",
            "resource_metadata=",
            "oidc_verify_access_token",
            "mcp_client_id",
            "oidc_bearer_ok",
        ):
            self.assertIn(snippet, source)


if __name__ == "__main__":
    unittest.main()
