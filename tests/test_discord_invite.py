"""Web UI から Discord bot を招待できる（GET /integrations/discord/invite）を検証する。

- app_id の導出: discord-bridge.json の token 先頭（base64 の bot ユーザーID）。
  baton.json の discord_client_id があればそちらが優先（token を baton に
  置かない運用）
- トークン自体は応答に含めない（app_id と URL だけ）
- 招待 URL は scope=bot%20applications.commands（スラッシュコマンドに必須）
- UI wiring（Discord タブ・招待ボタン）は SOURCE の文字列で確かめる
"""
import base64
import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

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
APP_ID = "1584249250081148950"


def make_token(app_id=APP_ID):
    head = base64.urlsafe_b64encode(app_id.encode()).decode().rstrip("=")
    return f"{head}.GhThCF.signature-part"


class InviteInfoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_dir = baton.CONFIG_DIR
        self.orig_load_config = baton.load_config
        baton.CONFIG_DIR = Path(self.tmp.name)
        self.config = {}
        baton.load_config = lambda: dict(self.config)

    def tearDown(self):
        baton.CONFIG_DIR = self.orig_dir
        baton.load_config = self.orig_load_config
        self.tmp.cleanup()

    def write_bridge(self, token):
        (baton.CONFIG_DIR / "discord-bridge.json").write_text(
            json.dumps({"token": token}), encoding="utf-8")

    def test_app_id_derived_from_token(self):
        self.write_bridge(make_token())
        info = baton.discord_invite_info()
        self.assertEqual(info["appId"], APP_ID)
        self.assertEqual(
            info["url"],
            "https://discord.com/oauth2/authorize?client_id=" + APP_ID
            + "&scope=bot%20applications.commands")
        # トークンは応答に出さない
        self.assertNotIn("GhThCF", json.dumps(info))

    def test_client_id_config_wins(self):
        # token から導出できるが、baton.json の discord_client_id が優先される
        self.write_bridge(make_token("999999999999999999"))
        self.config = {"discord_client_id": APP_ID}
        self.assertEqual(baton.discord_invite_info()["appId"], APP_ID)

    def test_missing_everything_is_400(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.discord_invite_info()
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("client_id", str(ctx.exception))

    def test_broken_token_is_400(self):
        self.write_bridge("not-a-token")
        with self.assertRaises(baton.RelayError):
            baton.discord_invite_info()

    def test_broken_json_is_400(self):
        (baton.CONFIG_DIR / "discord-bridge.json").write_text("{bad", encoding="utf-8")
        with self.assertRaises(baton.RelayError):
            baton.discord_invite_info()

    def test_route_registered(self):
        self.write_bridge(make_token())

        class Stub:
            def __init__(self):
                self.payload = None

            def send_payload(self, status, payload):
                self.payload = (status, payload)

        stub = Stub()
        baton.GET_ROUTES["/integrations/discord/invite"](stub, {})
        self.assertEqual(stub.payload[0], 200)
        self.assertEqual(stub.payload[1]["appId"], APP_ID)


class ClientIdValidationTest(unittest.TestCase):
    def test_valid_client_id(self):
        data = baton.validate_config_update({"discord_client_id": APP_ID})
        self.assertEqual(data["discord_client_id"], APP_ID)

    def test_empty_clears(self):
        data = baton.validate_config_update({"discord_client_id": "  "})
        self.assertEqual(data["discord_client_id"], "")

    def test_bad_values_rejected(self):
        # None は「未指定」（解除）として扱う既存の設定慣約どおり。
        for bad in ["abc", "123", APP_ID + "x", 1584249250081148950]:
            with self.assertRaises(baton.RelayError, msg=str(bad)):
                baton.validate_config_update({"discord_client_id": bad})

    def test_key_is_writable(self):
        self.assertIn("discord_client_id", baton.CONFIG_WRITABLE_KEYS)
        out = baton.sanitize_config({"discord_client_id": APP_ID})
        self.assertEqual(out["discord_client_id"], APP_ID)


class UiWiringTest(unittest.TestCase):
    def test_tab_and_pane_exist(self):
        self.assertIn('<button type="button" class="cfgtab" data-tab="discord"',
                      SOURCE)
        self.assertIn('<section class="cfgpane" data-pane="discord" hidden>',
                      SOURCE)
        self.assertIn('id="discord-invite-open"', SOURCE)
        self.assertIn('id="cfg-discord-client-id"', SOURCE)

    def test_tabs_and_show_config_tab(self):
        self.assertIn('"mcp", "discord", "usage"', SOURCE)
        start = SOURCE.index("function showConfigTab(")
        end = SOURCE.index("const tabs = ", start)
        body = SOURCE[start:end]
        self.assertIn('name === "discord"', body)
        self.assertIn("loadDiscordPanel()", body)

    def test_panel_loads_and_opens(self):
        start = SOURCE.index("async function loadDiscordPanel()")
        end = SOURCE.index("async function loadMcpPanel()", start)
        body = SOURCE[start:end]
        self.assertIn('"/integrations/discord/invite"', body)
        self.assertIn('"/integrations/discord/bindings"', body)
        self.assertIn("window.open(discordInvite.url", SOURCE)

    def test_config_roundtrip(self):
        self.assertIn('$("cfg-discord-client-id").value = config.discord_client_id',
                      SOURCE)
        self.assertIn('body["discord_client_id"] = $("cfg-discord-client-id")',
                      SOURCE)


if __name__ == "__main__":
    unittest.main()
