import importlib.machinery
import importlib.util
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

ISSUER = "https://idp.example/realms/test"
JWKS = {"keys": [{
    "kty": "RSA", "kid": "k1", "use": "sig", "alg": "RS256",
    "n": "uuq9DEfCA0kHX9zwNHmK45GtvWTyNVExc2j_BgEZ39MGyPAhkbNUqQltgAdIsBs6t03WsXRFkKOBSuYU7YyDugNeDMiYcXfRJRGUCyEOM6W2mjhn2gZL3f07v7aYTrEdUAJPRn6qdvCsVSjgZqh5Mq20p-Pjy4ep3f2JnWkOfye9puMP07a8dbWrBGYjVm-w4Yr5HP0EDtKSY6e3Apeh4gTdSUunGiVwb1qiEBhg_WpMNFchqJF0ePL1gjfbFE45xTgRxhhoF6O0D951z98YlQ3tM6o4gp-bJAxjv3FGhYVYYL9cF1BpptQPQtTaw_1Gx3LKjoH4sxd5hko2FzXFxw",
    "e": "AQAB",
}]}
TOKEN = (
    "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCIsImtpZCI6ImsxIn0."
    "eyJpc3MiOiJodHRwczovL2lkcC5leGFtcGxlL3JlYWxtcy90ZXN0IiwiYXVkIjoiYmF0b24i"
    "LCJzdWIiOiJ1c2VyMSIsImVtYWlsIjoiVXNlckBFeGFtcGxlLmNvbSIsIm5hbWUiOiJUZXN0"
    "IFVzZXIiLCJub25jZSI6ImFiYyIsImlhdCI6MTcwMDAwMDAwMCwiZXhwIjo0MTAyNDQ0ODAw"
    "fQ."
    "JmQQfHTonmFuEAkt0Vfjswfy3WQ6WuFhQzPxVWg4mZwuzeI3ahKkhUq7Ckb_h3zxajU-ZS7I"
    "BOw2Z6EVBu-wMYmZX9ERV03v8myg9walA4OSdeY3Uf4TNCbEhAOYjD8dpRbVb9QmHEUfYXM"
    "spE_EdaQSUslCGxuV7DIpvFCv2yAoJd0CjY4qD9HY9j_hUkhS6fMiDjDrlK9hji5VB49MIA"
    "7TZ98bZH3mpPw8ic5Pr1beZR2X6CINLagZAYPUrtXBU3-K_84uUNZ6sV-S13UIJL1mnqaks"
    "Q8C597WJk1OnM_mMd-rzZKJ3fsKF316ai_A5ifz4k1dG3bAknu0CyFXXw"
)
EXPIRED_TOKEN = (
    "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCIsImtpZCI6ImsxIn0."
    "eyJpc3MiOiJodHRwczovL2lkcC5leGFtcGxlL3JlYWxtcy90ZXN0IiwiYXVkIjoiYmF0b24i"
    "LCJzdWIiOiJ1c2VyMSIsImVtYWlsIjoidXNlckBleGFtcGxlLmNvbSIsIm5vbmNlIjoiYWJj"
    "IiwiaWF0IjoxMDAwMDAwMDAwLCJleHAiOjEwMDAwMDM2MDB9."
    "Tf49S4QCnsL_2LYSwmTjGriauCNYTZ4xRKa5eCir-4XNK6rqty3hn9SqFcCRXzwoxrgYoDQk"
    "nRu9d9WBjABcOS856LQzXdeVpBV_WYe-mIjLE5YgiFXJInfiEjzmvvjjmoV7bFJEAj68ZtU"
    "Pd3VnGnlVWm-WxM_tAoaH3RuGWgaq4ZshsDO8Or7JMjC66wZjRJmmK4ygTXTGz8Abk0Yj0Z"
    "sfiDdESxbwH2Jq1zCHtVputLjA2w0e8w6lPfmZb-3bvfubgRaze-WeU2g_ZxzGYwUk2HqbG"
    "ggNI6nWevLfym4K0g7FyRxBI76H872BOns6CeTY57lSK_cI95Px_KIjbg"
)


def make_oidc(**overrides):
    raw = {
        "issuer": ISSUER,
        "client_id": "baton",
        "client_secret": "s3cret",
        "allowed_emails": "User@Example.com",
    }
    raw.update(overrides)
    return baton.normalize_oidc_config(raw)


class OidcConfigTest(unittest.TestCase):
    def test_normalize_full(self):
        oidc = baton.normalize_oidc_config({
            "issuer": ISSUER + "/",
            "client_id": "baton",
            "client_secret": "secret",
            "scopes": ["email", "profile"],
            "allowed_emails": "A@Example.com, b@example.com",
            "allowed_domains": "@example.org",
            "session_hours": "12",
            "mcp_audience": " https://baton.kigawa.net/mcp ",
        })
        self.assertEqual(oidc["issuer"], ISSUER)
        self.assertEqual(oidc["scopes"], "openid email profile")
        self.assertEqual(oidc["allowed_emails"], ["a@example.com", "b@example.com"])
        self.assertEqual(oidc["allowed_domains"], ["example.org"])
        self.assertEqual(oidc["session_hours"], 12)
        self.assertEqual(oidc["mcp_audience"], "https://baton.kigawa.net/mcp")

    def test_disabled(self):
        self.assertIsNone(baton.normalize_oidc_config(None))
        self.assertIsNone(baton.normalize_oidc_config(False))
        self.assertIsNone(baton.normalize_oidc_config({}))

    def test_rejects(self):
        cases = [
            "not-a-dict",
            {"client_id": "baton", "client_secret": "x"},
            {"issuer": "ftp://idp.example", "client_id": "baton", "client_secret": "x"},
            {"issuer": ISSUER, "client_secret": "x"},
            {"issuer": ISSUER, "client_id": "baton"},
            {"issuer": ISSUER, "client_id": "baton", "client_secret": "x", "session_hours": 0},
            {"issuer": ISSUER, "client_id": "baton", "client_secret": "x", "token_auth_method": "x"},
            {"issuer": ISSUER, "client_id": "baton", "client_secret": "x", "secure_cookie": "yes"},
            {"issuer": ISSUER, "client_id": "baton", "client_secret": "x",
             "mcp_audience": "https://baton.kigawa.net/mcp extra"},
        ]
        for raw in cases:
            with self.assertRaises(baton.RelayError, msg=str(raw)):
                baton.normalize_oidc_config(raw)

    def test_public_client_needs_cookie_secret(self):
        oidc = baton.normalize_oidc_config({
            "issuer": ISSUER, "client_id": "baton", "cookie_secret": "cookie"})
        self.assertEqual(oidc["client_secret"], "")
        with self.assertRaises(baton.RelayError):
            baton.normalize_oidc_config({"issuer": ISSUER, "client_id": "baton"})

    def test_config_roundtrip_masks_secrets(self):
        oidc = make_oidc()
        data = baton.validate_config_update({"oidc": {
            "issuer": ISSUER, "client_id": "baton", "client_secret": "hidden"}})
        self.assertEqual(data["oidc"]["client_secret"], "hidden")
        shown = baton.sanitize_config({"oidc": oidc})
        self.assertTrue(shown["oidcSet"])
        self.assertTrue(shown["oidc"]["clientSecretSet"])
        self.assertNotIn("client_secret", shown["oidc"])
        self.assertNotIn("cookie_secret", shown["oidc"])
        self.assertIsNone(baton.validate_config_update({"oidc": None})["oidc"])


class OidcSessionTest(unittest.TestCase):
    def setUp(self):
        self.oidc = make_oidc()

    def test_session_roundtrip(self):
        cookie = baton.make_oidc_session(self.oidc, {
            "sub": "user1", "email": "user@example.com", "name": "User"})
        session = baton.read_oidc_session(self.oidc, "baton_session=" + cookie)
        self.assertEqual(session["email"], "user@example.com")
        self.assertEqual(session["sub"], "user1")

    def test_tampered_and_expired(self):
        cookie = baton.make_oidc_session(self.oidc, {"sub": "user1"})
        body, _, signature = cookie.partition(".")
        forged = baton._b64url_encode(json.dumps(
            {"email": "evil@example.com", "exp": time.time() + 999}).encode()) + "." + signature
        self.assertIsNone(baton.read_oidc_session(self.oidc, "baton_session=" + forged))
        self.assertIsNone(baton.read_oidc_session(
            self.oidc, "baton_session=" + cookie, now=time.time() + 100000))
        self.assertIsNone(baton.read_oidc_session(self.oidc, "baton_session=" + body))

    def test_other_issuer_cannot_forge(self):
        other = make_oidc(issuer="https://other.example")
        cookie = baton.make_oidc_session(other, {"sub": "user1"})
        self.assertIsNone(baton.read_oidc_session(self.oidc, "baton_session=" + cookie))

    def test_safe_next(self):
        self.assertEqual(baton.safe_next_path("/x?y=1"), "/x?y=1")
        for bad in ("https://evil.example", "//evil.example", "", "\\\\evil", "/a\nb"):
            self.assertEqual(baton.safe_next_path(bad), "/")


class OidcLoginTest(unittest.TestCase):
    def setUp(self):
        self.oidc = make_oidc()
        self.metadata = {
            "issuer": ISSUER,
            "authorization_endpoint": "https://idp.example/auth",
            "token_endpoint": "https://idp.example/token",
            "jwks_uri": "https://idp.example/jwks",
        }

    def test_login_url_and_state(self):
        with mock.patch.object(baton, "oidc_metadata", return_value=self.metadata):
            url, cookie = baton.oidc_login_url(
                self.oidc, "https://baton.example/auth/callback", "/chat")
        parsed = baton.urllib.parse.urlparse(url)
        query = baton.urllib.parse.parse_qs(parsed.query)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertIn("code_challenge", query)
        self.assertEqual(query["redirect_uri"], ["https://baton.example/auth/callback"])
        pending = baton.oidc_unpack(cookie, self.oidc)
        self.assertEqual(pending["next"], "/chat")
        self.assertEqual(pending["state"], query["state"][0])
        self.assertEqual(pending["nonce"], query["nonce"][0])

    def test_id_token_verify(self):
        with mock.patch.object(baton, "oidc_http_json", return_value=JWKS):
            baton.OIDC_CACHE["jwks"].clear()
            claims = baton.oidc_verify_id_token(self.oidc, TOKEN, "abc", self.metadata)
            self.assertEqual(claims["email"], "User@Example.com")
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_id_token(self.oidc, TOKEN, "wrong", self.metadata)
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_id_token(self.oidc, EXPIRED_TOKEN, "abc", self.metadata)
            broken = TOKEN[:-4] + "AAAA"
            with self.assertRaises(baton.RelayError):
                baton.oidc_verify_id_token(self.oidc, broken, "abc", self.metadata)

    def test_allow_list(self):
        self.assertTrue(baton.oidc_allowed(self.oidc, {"email": "user@example.com"}))
        self.assertFalse(baton.oidc_allowed(self.oidc, {"email": "other@example.com"}))
        domains = make_oidc(allowed_emails="", allowed_domains="example.org")
        self.assertTrue(baton.oidc_allowed(domains, {"email": "a@example.org"}))
        self.assertFalse(baton.oidc_allowed(domains, {"email": "a@example.com"}))
        open_oidc = make_oidc(allowed_emails="")
        self.assertTrue(baton.oidc_allowed(open_oidc, {"email": "any@example.net"}))


class OidcWiringTest(unittest.TestCase):
    def handler(self, token="", email="", oidc=None, cookie=None):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(token=token, require_email=email, oidc=oidc)
        handler.headers = {"Cookie": cookie} if cookie else {}
        handler.path = "/"
        return handler

    def test_authorized_with_session(self):
        oidc = make_oidc()
        cookie = "baton_session=" + baton.make_oidc_session(oidc, {"sub": "u"})
        self.assertTrue(self.handler(oidc=oidc, cookie=cookie).authorized(""))
        self.assertFalse(self.handler(oidc=oidc).authorized(""))
        # OIDC と併用するトークンはスクリプト用に残す。
        self.assertTrue(self.handler(token="t", oidc=oidc).authorized("token=t"))

    def test_routes_wired(self):
        for snippet in (
            '"/auth/login"', '"/auth/callback"', '"/auth/status"',
            "handle_auth_route", "send_unauthorized", "oidc_verify_id_token",
            'id="cfg-oidc-on"', 'data.login', "/auth/logout",
            "end_session_endpoint", "send_logged_out",
        ):
            self.assertIn(snippet, SOURCE)
        self.assertNotIn('self.send_payload(401, {"error": "unauthorized"})', SOURCE)


class MetadataStaleTest(unittest.TestCase):
    """discovery の取り直しは裏側で行い、ログインと監視を止めない。"""

    def setUp(self):
        baton.OIDC_CACHE["metadata"].pop(ISSUER, None)
        baton.OIDC_CACHE["meta_refresh"].pop(ISSUER, None)
        self.addCleanup(baton.OIDC_CACHE["metadata"].pop, ISSUER, None)
        self.addCleanup(baton.OIDC_CACHE["meta_refresh"].pop, ISSUER, None)

    def _wait_refresh_done(self):
        deadline = time.time() + 5
        while baton.OIDC_CACHE["meta_refresh"].get(ISSUER) and time.time() < deadline:
            time.sleep(0.01)

    def test_expired_serves_stale_and_refreshes_in_background(self):
        stale = {"authorization_endpoint": ISSUER + "/auth",
                 "token_endpoint": ISSUER + "/token",
                 "jwks_uri": ISSUER + "/jwks"}
        baton.OIDC_CACHE["metadata"][ISSUER] = (
            time.time() - baton.OIDC_CACHE_TTL - 10, stale)
        calls = []

        def fail(url):
            calls.append(url)
            raise baton.RelayError("OIDC discovery に接続できません", 503)

        with mock.patch.object(baton, "oidc_http_json", side_effect=fail):
            out = baton.oidc_metadata(make_oidc())
        self.assertEqual(out, stale)  # 古い内容で即返る（ブロックしない）
        self._wait_refresh_done()
        self.assertEqual(len(calls), 1)  # 裏で1回だけ取り直した
        self.assertFalse(baton.OIDC_CACHE["meta_refresh"].get(ISSUER))

    def test_expired_and_refresh_success_updates_cache(self):
        stale = {"authorization_endpoint": ISSUER + "/auth",
                 "token_endpoint": ISSUER + "/token",
                 "jwks_uri": ISSUER + "/jwks"}
        baton.OIDC_CACHE["metadata"][ISSUER] = (
            time.time() - baton.OIDC_CACHE_TTL - 10, stale)
        fresh = dict(stale)
        with mock.patch.object(baton, "oidc_http_json", return_value=fresh):
            out = baton.oidc_metadata(make_oidc())
        self.assertEqual(out, stale)  # 呼び出しには古い内容
        self._wait_refresh_done()
        self.assertEqual(baton.OIDC_CACHE["metadata"][ISSUER][1], fresh)  # 裏で更新

    def test_no_cache_failure_raises(self):
        with mock.patch.object(baton, "oidc_http_json",
                               side_effect=baton.RelayError("down", 503)):
            with self.assertRaises(baton.RelayError):
                baton.oidc_metadata(make_oidc())


if __name__ == "__main__":
    unittest.main()
