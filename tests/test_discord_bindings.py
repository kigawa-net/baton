"""Discord 接続表（/integrations/discord/bindings）を実 HTTP サーバーで検証する。

- 作成・一覧・解除（1 チャンネル 1 セッションの一意制約を含む）
- 発言元（origin）が会話の描画に現れること（橋渡し側の重複防止の目印）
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

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_discord_bindings", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_discord_bindings", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False


def make_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
    server.directory = tempfile.mkdtemp(prefix="baton-discord-bindings-")
    server.token = ""
    server.require_email = ""
    server.oidc = None
    server.cors = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % server.server_address[1]

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    return base, stop


def call(base, method, path, body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status, json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8")
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, {"error": raw}


class DiscordBindingsTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("BATON_DB_HOST", None)  # ファイル（ホスト単体）で保存する
        self.tmp = tempfile.TemporaryDirectory(prefix="baton-discord-state-")
        self.addCleanup(self.tmp.cleanup)
        self.original_file = baton.DISCORD_BINDING_FILE
        baton.DISCORD_BINDING_FILE = Path(self.tmp.name) / "discord-bindings.json"
        self.addCleanup(setattr, baton, "DISCORD_BINDING_FILE", self.original_file)
        self.base, self.stop = make_server()
        self.addCleanup(self.stop)

    def test_create_list_delete(self):
        status, payload = call(self.base, "POST", "/integrations/discord/bindings", {
            "channelID": "123456789012345678",
            "guildID": "987654321098765432",
            "sessionID": "ses_discord001",
            "createdBy": "user-1",
        })
        self.assertEqual(200, status, payload)
        binding = payload["binding"]
        self.assertTrue(binding["id"].startswith("dcb_"))
        self.assertEqual("123456789012345678", binding["channelID"])
        self.assertEqual("ses_discord001", binding["sessionID"])
        self.assertEqual("987654321098765432", binding["guildID"])
        self.assertEqual("user-1", binding["createdBy"])

        status, payload = call(self.base, "GET", "/integrations/discord/bindings")
        self.assertEqual(200, status, payload)
        self.assertEqual([binding["id"]], [b["id"] for b in payload["bindings"]])

        # 永続化されている（再起動後も読める）
        saved = json.loads(baton.DISCORD_BINDING_FILE.read_text(encoding="utf-8"))
        self.assertEqual(binding["id"], saved[0]["id"])

        status, payload = call(
            self.base, "DELETE",
            "/integrations/discord/bindings/" + binding["id"])
        self.assertEqual(200, status, payload)
        self.assertEqual(binding["id"], payload["binding"]["id"])

        status, payload = call(self.base, "GET", "/integrations/discord/bindings")
        self.assertEqual([], payload["bindings"])

    def test_channel_and_session_are_unique(self):
        body = {"channelID": "123456789012345678", "sessionID": "ses_one"}
        status, _payload = call(self.base, "POST", "/integrations/discord/bindings", body)
        self.assertEqual(200, status)

        # 同じチャンネルへの二重接続
        status, payload = call(self.base, "POST", "/integrations/discord/bindings",
                               {"channelID": "123456789012345678", "sessionID": "ses_two"})
        self.assertEqual(409, status, payload)

        # 同じセッションへの二重接続
        status, payload = call(self.base, "POST", "/integrations/discord/bindings",
                               {"channelID": "223456789012345678", "sessionID": "ses_one"})
        self.assertEqual(409, status, payload)

        status, payload = call(self.base, "GET", "/integrations/discord/bindings")
        self.assertEqual(1, len(payload["bindings"]))

    def test_rejects_bad_ids(self):
        status, _payload = call(self.base, "POST", "/integrations/discord/bindings",
                                {"channelID": "not-a-channel", "sessionID": "ses_one"})
        self.assertEqual(400, status)

        status, _payload = call(self.base, "POST", "/integrations/discord/bindings",
                                {"channelID": "123456789012345678", "sessionID": "nope"})
        self.assertEqual(400, status)

        status, _payload = call(self.base, "DELETE",
                                "/integrations/discord/bindings/dcb_bad")
        self.assertEqual(400, status)

        status, _payload = call(
            self.base, "DELETE",
            "/integrations/discord/bindings/dcb_0123456789abcdef")
        self.assertEqual(404, status)


class OriginRenderTest(unittest.TestCase):
    """発言元（metadata.origin）が会話の描画に残ること。"""

    def test_origin_is_exposed_for_discord_messages(self):
        messages = [
            {"type": "user", "id": "msg_from_discord", "text": "Discord から",
             "metadata": {"origin": "discord", "originName": "kigawa"}},
            {"type": "user", "id": "msg_from_web", "text": "Web UI から"},
            {"type": "assistant", "id": "msg_answer", "content": [{"type": "text", "text": "了解"}]},
        ]
        result = baton._render_conversation(messages)
        self.assertEqual(["user", "user", "assistant"], [m["role"] for m in result])
        self.assertEqual("discord", result[0]["origin"])
        self.assertEqual("kigawa", result[0]["originName"])
        # 発言元の無い発言には origin キー自体を出さない（UI の payload を広げない）
        self.assertNotIn("origin", result[1])


if __name__ == "__main__":
    unittest.main()
