"""Discord Bridge ↔ 実 baton サーバーの結合テスト。

フェイク OpenCode の上で、橋渡しが baton の HTTP API を通して
「接続 → 同期（接続前の履歴は流さない）→ Discord からの送信 →
応答は1回だけ Discord へ」まで完結することを確かめる。

- プロンプトには metadata.origin=discord が載ること（baton が opencode へ渡す）
- /messages の描画に origin が現れること（橋渡しの重複防止の目印）
"""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

loader = importlib.machinery.SourceFileLoader("baton_bridge_http", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_bridge_http", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton.PROMPT_IDS.clear()
baton._limit_cache = {"at": 0.0, "limits": None}
baton.PROMPT_IDS_WAIT = 5.0

loader2 = importlib.machinery.SourceFileLoader(
    "discord_bridge_http", str(ROOT / "baton-discord-bridge"))
spec2 = importlib.util.spec_from_loader("discord_bridge_http", loader2)
bridge = importlib.util.module_from_spec(spec2)
loader2.exec_module(bridge)

try:
    from test_send_integrity import FakeOC  # noqa: F401 - discover 経由の import
except ImportError:  # 単体実行（python3 -m unittest tests.xxx）のとき
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_send_integrity import FakeOC  # noqa: F401


def make_server(oc):
    server = ThreadingHTTPServer(("127.0.0.1", 0), baton.Handler)
    server.directory = tempfile.mkdtemp(prefix="baton-discord-http-")
    server.token = ""
    server.require_email = ""
    server.oidc = None
    server.cors = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    orig_oc = baton.oc_request
    baton.oc_request = oc
    base = "http://127.0.0.1:%d" % server.server_address[1]

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        baton.oc_request = orig_oc

    return base, stop


def assistant(text, mid):
    return {"type": "assistant", "id": mid, "finish": "stop",
            "content": [{"type": "text", "text": text}],
            "time": {"created": int(time.time() * 1000)}}


def user(text, mid, metadata=None):
    message = {"type": "user", "id": mid, "text": text,
               "time": {"created": int(time.time() * 1000)}}
    if metadata:
        message["metadata"] = metadata
    return message


class BridgeHttpTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("BATON_DB_HOST", None)
        self.tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-http-")
        self.addCleanup(self.tmp.cleanup)
        # 接続表の保存先を一時ファイルへ
        self.original_file = baton.DISCORD_BINDING_FILE
        baton.DISCORD_BINDING_FILE = Path(self.tmp.name) / "discord-bindings.json"
        self.addCleanup(setattr, baton, "DISCORD_BINDING_FILE", self.original_file)

        self.oc = FakeOC(messages={})
        self.base, self.stop = make_server(self.oc)
        self.addCleanup(self.stop)
        self.state = bridge.BridgeState(Path(self.tmp.name) / "state.json")
        self.core = bridge.BridgeCore(
            bridge.BatonAPI(self.base), self.state, log=lambda _text: None)
        baton.integration_events_clear()
        baton._INTEGRATION_SNAPSHOT.clear()
        baton._INTEGRATION_ERROR.clear()
        self.addCleanup(baton.integration_events_clear)
        self.addCleanup(baton._INTEGRATION_SNAPSHOT.clear)
        self.addCleanup(baton._INTEGRATION_ERROR.clear)
        self.addCleanup(baton.wake_context, False)

    def test_full_loop(self):
        session_id = "ses_1"
        # OpenCode 側には接続前から会話がある
        self.oc.messages[session_id] = [assistant("接続前の応答", "msg_old")]
        self.oc.active = [session_id]

        # --- 接続（接続前の履歴は Discord に流さない）
        binding, history = self.core.link("111111111111111111", session_id)
        self.assertEqual(1, history)
        batch = self.core.sync(binding)
        self.assertEqual([], batch.posts)

        # --- Discord からの発言が baton を通り、metadata.origin 付きで opencode へ
        result = self.core.send_from_discord(
            "111111111111111111", "raft の方針を決めて", "987654321098765432",
            author_name="kigawa", author_id="424242424242424242")
        self.assertEqual(session_id, result["sessionID"])
        self.assertEqual(1, len(self.oc.prompts))
        sent = self.oc.prompts[0]
        self.assertEqual("raft の方針を決めて", sent["text"])
        self.assertEqual("discord", (sent.get("metadata") or {}).get("origin"))
        self.assertEqual("kigawa", (sent.get("metadata") or {}).get("originName"))

        # --- opencode が会話を返す（Discord 発のユーザー発言 + 応答）
        # tail 取得は新しい順、baton 側で古い順に並べ替える
        self.oc.messages[session_id] = [
            assistant("まず状況を確認します", "msg_reply"),
            user("raft の方針を決めて", "msg_echo",
                 {"origin": "discord", "originName": "kigawa"}),
        ]

        # /messages の描画に origin が現れること（重複防止の目印）
        status, payload = self._get(
            "/messages?sessionID=%s&limit=10&tail=1" % session_id)
        self.assertEqual(200, status, payload)
        roles = {m["role"]: m for m in payload["messages"]}
        self.assertEqual("discord", roles["user"]["origin"])

        # --- 同期: Discord 発の発言は黙らせ、応答だけを投稿する
        batch = self.core.sync(binding)
        self.assertEqual([("msg_reply", "まず状況を確認します")], batch.posts)
        self.core.commit(binding, batch, len(batch.posts))

        # --- 2 回目の同期では何も出ない
        batch = self.core.sync(binding)
        self.assertEqual([], batch.posts)

        # --- Web UI からの発言はそのまま Discord へ届く
        self.oc.messages[session_id] = [
            user("Web UI から", "msg_web"),
            assistant("まず状況を確認します", "msg_reply"),
            user("raft の方針を決めて", "msg_echo",
                 {"origin": "discord", "originName": "kigawa"}),
        ]
        batch = self.core.sync(binding)
        self.assertEqual([("msg_web", "Web UI から")], batch.posts)

        # --- 解除すると接続表と状態が消え、セッションは残る
        unbound = self.core.unlink("111111111111111111")
        self.assertEqual(session_id, unbound["sessionID"])
        self.assertEqual([], self.core.bindings())
        self.assertEqual({}, self.state.data["channels"])
        # unlink はセッションを消さない
        self.assertEqual([], self.oc.deleted)

    def test_event_stream_drives_sync(self):
        """baton の定期巡回がイベントを出し、それを読むと同期に繋がる。"""
        session_id = "ses_1"
        self.oc.messages[session_id] = [assistant("接続前の応答", "msg_old")]
        binding, _history = self.core.link("111111111111111111", session_id)

        # 巡回1回目は現在の状態を覚えるだけ（イベントは出ない）
        baton.integration_events_tick()
        self.assertEqual([], baton.integration_events_all())

        # 新しい応答が届いた
        self.oc.messages[session_id] = [
            assistant("新しい応答", "msg_new"),
            assistant("接続前の応答", "msg_old"),
        ]
        before = baton.integration_events_seq()
        baton.integration_events_tick()
        produced = baton.integration_events_all()
        self.assertEqual(["message.created"], [e["type"] for e in produced])

        # SSE からそのイベントを取り直せる（再開位置 = before）。
        # サーバーは接続を開いたまま待つので、取り分が揃ったら打ち切る。
        stream = bridge.BatonAPI(self.base)
        received = []
        want = len(produced) + 1  # open ＋ 各イベント
        for item in stream.event_stream(
                before, stop=lambda: len(received) >= want):
            received.append(item)
        self.assertEqual("open", received[0]["type"])
        self.assertEqual([e["id"] for e in produced],
                         [item.get("id") for item in received[1:]])
        self.assertEqual("ses_1", received[1]["data"]["sessionID"])

        # イベントを受けて同期すると、新しい応答だけが Discord 側に出る
        batch = self.core.sync(binding)
        self.assertEqual([("msg_new", "新しい応答")], batch.posts)
        self.core.commit(binding, batch, len(batch.posts))
        self.assertEqual([], self.core.sync(binding).posts)

    def test_binding_endpoints_used_by_bridge(self):
        # 橋渡しが使う3本が実サーバーで動くこと（一覧は空から始まる）
        self.assertEqual([], self.core.bindings())
        binding, _history = self.core.link("111111111111111111", "ses_1")
        self.assertEqual("ses_1", binding["sessionID"])
        listed = self.core.bindings()
        self.assertEqual([binding["id"]], [b["id"] for b in listed])
        # 二重接続は baton 側の一意制約で弾かれる
        with self.assertRaises(bridge.BatonError) as caught:
            self.core.link("111111111111111111", "ses_other")
        self.assertEqual(409, caught.exception.status)

    def _get(self, path):
        req = urllib.request.Request(self.base + path)
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, {"error": raw}


if __name__ == "__main__":
    unittest.main()
