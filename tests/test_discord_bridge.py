"""baton-discord-bridge の心臓部（Discord に依存しない部分）を検証する。

Discord の SDK は使わず、baton 側をフェイクにして次を確かめる。

- 接続前の履歴を Discord に流さないこと（接続直後の同期が沈黙する）
- Discord から送った発言を再投稿しないこと（metadata.origin での識別）
- 会話の新しい分だけを1回ずつ投稿すること（既読カーソルの永続化）
- `/baton link|new|unlink|status` の応答文
"""
import importlib.machinery
import importlib.util
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "baton_discord_bridge", str(ROOT / "baton-discord-bridge"))
spec = importlib.util.spec_from_loader("baton_discord_bridge", loader)
bridge = importlib.util.module_from_spec(spec)
loader.exec_module(bridge)


class FakeBaton:
    """BridgeCore が使う API の最小の見せかけ。"""

    def __init__(self):
        self._bindings = []
        self.sessions_data = {}
        self.messages_data = {}
        self.prompts = []
        self.bound_session = None  # bind した回数
        self.policies = {}
        self.current_model = {"providerID": "go", "id": "m1"}
        self.models_data = [{"providerID": "go", "id": "m1"},
                            {"providerID": "p2", "id": "m2"}]

    def health(self):
        return {"version": "test", "directory": "/tmp"}

    def bindings(self):
        return [dict(item) for item in self._bindings]

    def bind(self, channel_id, session_id, guild_id=None, created_by=None):
        channel_id = str(channel_id)
        if any(b["channelID"] == channel_id for b in self._bindings):
            raise bridge.BatonError("このチャンネルは既に接続されています。", 409)
        if any(b["sessionID"] == session_id for b in self._bindings):
            raise bridge.BatonError(
                "このセッションは既に別のチャンネルと接続されています。", 409)
        self.bound_session = session_id
        binding = {"id": "dcb_%016x" % (len(self._bindings) + 1),
                   "channelID": channel_id, "guildID": guild_id,
                   "sessionID": session_id, "createdBy": created_by}
        self._bindings.append(binding)
        return dict(binding)

    def unbind(self, binding_id):
        target = next((b for b in self._bindings if b["id"] == binding_id), None)
        if target is None:
            raise bridge.BatonError("接続が見つかりません。", 404)
        self._bindings.remove(target)
        return {"ok": True, "binding": dict(target)}

    def sessions(self, limit=50, search=""):
        items = list(self.sessions_data.values())
        if search:
            items = [s for s in items if search in str(s.get("title") or "")]
        return items[:limit]

    def create_session(self, title=None, directory=None):
        session_id = "ses_created%02d" % (len(self.sessions_data) + 1)
        session = {"id": session_id, "title": title or "", "active": False}
        self.sessions_data[session_id] = session
        self.messages_data.setdefault(session_id, [])
        return dict(session)

    def messages(self, session_id, limit=100):
        if session_id not in self.messages_data:
            raise bridge.BatonError("セッションが見つかりません。", 404)
        return {}, list(self.messages_data[session_id])[-limit:]

    def prompt(self, body):
        if body.get("sessionID") not in self.messages_data:
            raise bridge.BatonError("セッションが見つかりません。", 404)
        self.prompts.append(dict(body))
        return {"sessionID": body.get("sessionID"), "itemID": "item-1"}

    def models(self):
        return [dict(m) for m in self.models_data]

    def providers(self):
        seen = []
        for model in self.models_data:
            if model["providerID"] not in seen:
                seen.append(model["providerID"])
        return seen

    def provider_policy(self, session_id):
        return dict(self.policies.get(session_id) or {"mode": "auto"})

    def set_provider_policy(self, session_id, policy):
        mode = (policy or {}).get("mode") or "auto"
        if mode == "auto":
            self.policies.pop(session_id, None)
            return {"mode": "auto"}
        if mode == "provider-fixed" and policy.get("providerId") not in (
                self.providers()):
            raise bridge.BatonError(
                f"プロバイダーがありません: {policy.get('providerId')}", 404)
        if mode == "model-fixed" and not any(
                m["providerID"] == policy.get("providerId")
                and m["id"] == policy.get("modelId")
                for m in self.models_data):
            raise bridge.BatonError(
                f"モデルがありません: {policy.get('providerId')}/"
                f"{policy.get('modelId')}", 404)
        self.policies[session_id] = dict(policy)
        return dict(policy)

    def session_model(self, session_id):
        if session_id not in self.sessions_data and not self._bindings:
            raise bridge.BatonError("セッションが見つかりません。", 404)
        return dict(self.current_model)


def make_core(baton=None, tmp=None):
    baton = baton or FakeBaton()
    state = bridge.BridgeState(Path(tmp) / "state.json")
    return bridge.BridgeCore(baton, state, log=lambda _text: None), baton, state


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(self.tmp.cleanup)

    def test_link_baselines_history(self):
        core, baton, state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = [
            {"role": "user", "id": "msg_1", "text": "過去の発言"},
            {"role": "assistant", "id": "msg_2", "text": "過去の応答"},
        ]

        binding, history = core.link("111111111111111111", "ses_a")
        self.assertEqual(2, history)
        self.assertEqual("ses_a", binding["sessionID"])

        # 接続前の履歴は Discord に流さない
        batch = core.sync(binding)
        self.assertEqual([], batch.posts)

    def test_new_conversation_is_posted_once(self):
        core, baton, _state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = []
        binding, _history = core.link("111111111111111111", "ses_a")

        baton.messages_data["ses_a"] = [
            {"role": "user", "id": "msg_1", "text": "やあ",
             "origin": "discord", "originName": "kigawa"},
            {"role": "assistant", "id": "msg_2", "text": "こんにちは"},
        ]
        batch = core.sync(binding)
        # Discord から来た発言は黙らせ、応答だけを投げる
        self.assertEqual([("msg_2", "こんにちは")], batch.posts)
        core.commit(binding, batch, len(batch.posts))

        # 2 回目は何も出ない（既読）
        baton.messages_data["ses_a"].append(
            {"role": "assistant", "id": "msg_2", "text": "こんにちは"})
        batch = core.sync(binding)
        self.assertEqual([], batch.posts)

    def test_web_ui_message_is_forwarded(self):
        core, baton, _state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = []
        binding, _history = core.link("111111111111111111", "ses_a")

        baton.messages_data["ses_a"] = [
            {"role": "user", "id": "msg_1", "text": "Web UI からの発言"},
        ]
        batch = core.sync(binding)
        self.assertEqual([("msg_1", "Web UI からの発言")], batch.posts)

    def test_partial_commit_resends_only_unsent(self):
        core, baton, _state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = []
        binding, _history = core.link("111111111111111111", "ses_a")

        baton.messages_data["ses_a"] = [
            {"role": "assistant", "id": "msg_1", "text": "1 つ目"},
            {"role": "assistant", "id": "msg_2", "text": "2 つ目"},
        ]
        batch = core.sync(binding)
        self.assertEqual(2, len(batch.posts))
        # 1 件目だけ投稿できた（2 件目で失敗）
        core.commit(binding, batch, 1)

        batch = core.sync(binding)
        self.assertEqual([("msg_2", "2 つ目")], batch.posts)

    def test_state_survives_restart(self):
        core, baton, _state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = [
            {"role": "assistant", "id": "msg_1", "text": "最初の応答"},
        ]
        binding, _history = core.link("111111111111111111", "ses_a")
        batch = core.sync(binding)
        core.commit(binding, batch, len(batch.posts))

        # 再起動（状態はファイルから戻る）
        state2 = bridge.BridgeState(Path(self.tmp.name) / "state.json")
        core2 = bridge.BridgeCore(baton, state2, log=lambda _text: None)
        batch = core2.sync(binding)
        self.assertEqual([], batch.posts)

    def test_state_loss_baselines_again(self):
        """状態ファイルが消えても、接続前と同じく履歴は流さない。"""
        core, baton, _state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = [
            {"role": "assistant", "id": "msg_1", "text": "古い応答"},
        ]
        binding, _history = core.link("111111111111111111", "ses_a")
        core.sync(binding)

        fresh = bridge.BridgeCore(baton, bridge.BridgeState(
            Path(self.tmp.name) / "なし.json"), log=lambda _text: None)
        batch = fresh.sync(binding)
        self.assertEqual([], batch.posts)

    def test_unlink_forgets_state(self):
        core, baton, state = make_core(tmp=self.tmp.name)
        baton.messages_data["ses_a"] = []
        core.link("111111111111111111", "ses_a")

        binding = core.unlink("111111111111111111")
        self.assertEqual("ses_a", binding["sessionID"])
        self.assertIsNone(core.binding("111111111111111111"))
        self.assertEqual({}, state.data["channels"])

        # セッションは残る（unlink が削除しないこと）
        self.assertIn("ses_a", baton.messages_data)

    def test_link_rejects_unknown_session(self):
        core, baton, _state = make_core(tmp=self.tmp.name)
        with self.assertRaises(bridge.BatonError):
            core.link("111111111111111111", "ses_missing")
        # 接続は作られない（確認が先、作成は後）
        self.assertEqual([], baton.bindings())


class SendFromDiscordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(self.tmp.cleanup)
        self.core, self.baton, _state = make_core(tmp=self.tmp.name)
        self.baton.messages_data["ses_a"] = []
        self.core.link("111111111111111111", "ses_a")

    def test_prompt_carries_origin_and_pending_id(self):
        result = self.core.send_from_discord(
            "111111111111111111", "テスト送信", "987654321098765432",
            author_name="kigawa", author_id="424242424242424242",
            urls=["https://example.com/a.png"])
        self.assertEqual("ses_a", result["sessionID"])
        body = self.baton.prompts[0]
        self.assertEqual("ses_a", body["sessionID"])
        self.assertEqual("テスト送信", body["text"])
        self.assertEqual("dsc_987654321098765432", body["pendingId"])
        self.assertEqual("discord", body["metadata"]["origin"])
        self.assertEqual("kigawa", body["metadata"]["originName"])
        self.assertEqual("424242424242424242", body["metadata"]["userID"])
        self.assertEqual(["https://example.com/a.png"], body["urls"])

    def test_unbound_channel_sends_nothing(self):
        result = self.core.send_from_discord(
            "222222222222222222", "無関係", "1")
        self.assertIsNone(result)
        self.assertEqual([], self.baton.prompts)


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(self.tmp.cleanup)
        self.core, self.baton, _state = make_core(tmp=self.tmp.name)
        self.baton.sessions_data["ses_old"] = {
            "id": "ses_old", "title": "既存セッション", "active": True}
        self.baton.messages_data["ses_old"] = []

    def test_link_with_session_id(self):
        text = bridge.command_link(self.core, "111111111111111111", "ses_old")
        self.assertIn("接続しました", text)
        self.assertIn("ses_old", text)
        self.assertIn("流しません", text)
        self.assertEqual("ses_old", self.core.binding("111111111111111111")["sessionID"])

    def test_link_without_session_id_lists_recent(self):
        text = bridge.command_link(self.core, "111111111111111111")
        self.assertIn("ses_old", text)
        self.assertIn("既存セッション", text)
        self.assertIsNone(self.core.binding("111111111111111111"))

    def test_new_creates_and_links(self):
        text = bridge.command_new(self.core, "111111111111111111", "raft実装")
        self.assertIn("作成して接続しました", text)
        binding = self.core.binding("111111111111111111")
        self.assertTrue(binding["sessionID"].startswith("ses_created"))
        self.assertEqual("raft実装",
                         self.baton.sessions_data[binding["sessionID"]]["title"])

    def test_status_and_unlink(self):
        bridge.command_link(self.core, "111111111111111111", "ses_old")
        text = bridge.command_status(self.core, "111111111111111111")
        self.assertIn("ses_old", text)
        self.assertIn("実行中", text)
        self.assertIn("既存セッション", text)

        text = bridge.command_unlink(self.core, "111111111111111111")
        self.assertIn("解除しました", text)
        self.assertIn("残しています", text)
        text = bridge.command_status(self.core, "111111111111111111")
        self.assertIn("未接続", text)

    def test_unbound_status(self):
        self.assertIn("未接続", bridge.command_status(self.core, "333333333333333333"))

    def test_parse_command(self):
        self.assertEqual(("link", "ses_x"),
                         bridge.parse_command("/baton link ses_x"))
        self.assertEqual(("new", ""),
                         bridge.parse_command("/baton new"))
        self.assertEqual(("status", ""),
                         bridge.parse_command("  /baton status  "))
        self.assertEqual(("help", ""), bridge.parse_command("/baton"))
        self.assertEqual(("unknown", "stop"), bridge.parse_command("/baton stop"))
        self.assertIsNone(bridge.parse_command("別の話"))
        self.assertIsNone(bridge.parse_command("/batonx link"))

    def test_unlinked_hint_only_when_mentioned(self):
        # 関係ないチャンネルでは無言（返信はメンションされたときだけ）
        self.assertIsNone(bridge.unlinked_hint(False))
        self.assertIsNone(bridge.unlinked_hint(False, "/baton"))
        text = bridge.unlinked_hint(True)
        self.assertIn("未接続", text)
        self.assertIn("/baton link", text)


class ProviderCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(self.tmp.cleanup)
        self.core, self.baton, _state = make_core(tmp=self.tmp.name)
        self.baton.sessions_data["ses_old"] = {
            "id": "ses_old", "title": "既存セッション", "active": True}
        self.baton.messages_data["ses_old"] = []
        self.channel = "111111111111111111"
        bridge.command_link(self.core, self.channel, "ses_old")

    def test_unbound_channel_reports(self):
        self.assertIn("未接続",
                      bridge.command_provider(self.core, "999999999999999999"))
        self.assertIn("未接続",
                      bridge.command_model(self.core, "999999999999999999"))

    def test_provider_without_argument_lists_choices(self):
        text = bridge.command_provider(self.core, self.channel)
        self.assertIn("方針: 自動", text)
        self.assertIn("go, p2", text)
        self.assertIn("provider auto", text)

    def test_provider_sets_and_clears(self):
        text = bridge.command_provider(self.core, self.channel, "p2")
        self.assertIn("プロバイダー固定: p2", text)
        self.assertEqual({"mode": "provider-fixed", "providerId": "p2"},
                         self.baton.policies["ses_old"])
        # 一覧にも方針が出る
        self.assertIn("プロバイダー固定: p2",
                      bridge.command_provider(self.core, self.channel))
        text = bridge.command_provider(self.core, self.channel, "auto")
        self.assertIn("解除しました", text)
        self.assertEqual({}, self.baton.policies)

    def test_provider_rejects_unknown(self):
        text = bridge.command_provider(self.core, self.channel, "ghost")
        self.assertIn("設定できません", text)
        self.assertIn("ghost", text)

    def test_model_sets_and_clears(self):
        text = bridge.command_model(self.core, self.channel, "p2/m2")
        self.assertIn("モデル固定: p2/m2", text)
        self.assertEqual({"mode": "model-fixed", "providerId": "p2",
                          "modelId": "m2"}, self.baton.policies["ses_old"])
        text = bridge.command_model(self.core, self.channel, "auto")
        self.assertIn("解除しました", text)

    def test_model_requires_provider_slash_model(self):
        text = bridge.command_model(self.core, self.channel, "m2")
        self.assertIn("プロバイダー/モデル", text)
        text = bridge.command_model(self.core, self.channel, "ghost/m1")
        self.assertIn("設定できません", text)

    def test_model_without_argument_shows_current(self):
        text = bridge.command_model(self.core, self.channel)
        self.assertIn("現在のモデル: `go/m1`", text)
        self.assertIn("利用可能なモデル", text)

    def test_status_shows_policy(self):
        bridge.command_provider(self.core, self.channel, "p2")
        text = bridge.command_status(self.core, self.channel)
        self.assertIn("方針: プロバイダー固定: p2", text)

    def test_commands_are_reachable(self):
        self.assertEqual(("provider", "p2"),
                         bridge.parse_command("/baton provider p2"))
        self.assertEqual(("model", "p2/m2"),
                         bridge.parse_command("/baton model p2/m2"))
        text = bridge.run_command(self.core, "provider", "p2", self.channel)
        self.assertIn("プロバイダー固定: p2", text)
        text = bridge.run_command(self.core, "model", "", self.channel)
        self.assertIn("現在のモデル", text)
        # ヘルプにも載せる
        self.assertIn("/baton provider", bridge.command_help())


class RenderTest(unittest.TestCase):
    def test_render_message_roles(self):
        self.assertIsNone(bridge.render_message(
            {"role": "user", "id": "m1", "text": "Discord 発", "origin": "discord"}))
        self.assertEqual("Web 発", bridge.render_message(
            {"role": "user", "id": "m1", "text": "Web 発"}))
        self.assertEqual("応答", bridge.render_message(
            {"role": "assistant", "id": "m2", "text": "応答"}))
        self.assertIsNone(bridge.render_message(
            {"role": "assistant", "id": "m2", "text": "  "}))
        self.assertEqual("⚠️ リクエストが失敗しました: 500", bridge.render_message(
            {"role": "error", "id": "m3", "text": "リクエストが失敗しました: 500"}))

    def test_render_pending_question_lists_options(self):
        text = bridge.render_message({
            "role": "question", "id": "call_1", "index": 0,
            "header": "確認", "text": "どれにしますか？", "pending": True,
            "options": [{"label": "A", "description": ""}, {"label": "B", "description": ""}],
        })
        self.assertIn("**確認**", text)
        self.assertIn("どれにしますか？", text)
        self.assertIn("- A", text)
        self.assertIn("- B", text)

    def test_question_keys_include_index(self):
        first = {"role": "question", "id": "call_1", "index": 0}
        second = {"role": "question", "id": "call_1", "index": 1}
        self.assertNotEqual(bridge.message_key(first), bridge.message_key(second))
        self.assertEqual("call_1", bridge.message_key(
            {"role": "assistant", "id": "call_1"}))

    def test_split_discord(self):
        self.assertEqual(["やあ"], bridge.split_discord("やあ"))
        self.assertEqual([], bridge.split_discord("   "))
        long = "\n".join("行%04d" % i for i in range(1000))
        chunks = bridge.split_discord(long)
        self.assertTrue(all(len(c) <= bridge.DISCORD_MESSAGE_LIMIT for c in chunks))
        self.assertEqual(long, "\n".join(chunks))
        # 改行の無い長文も分割される
        one_line = "x" * (bridge.DISCORD_MESSAGE_LIMIT * 2 + 5)
        chunks = bridge.split_discord(one_line)
        self.assertEqual(one_line, "".join(chunks))
        self.assertTrue(all(len(c) <= bridge.DISCORD_MESSAGE_LIMIT for c in chunks))


class BatonApiHeaderTest(unittest.TestCase):
    """baton が token と require_email の両方を要求している環境でも通るか。"""

    def test_token_and_auth_headers_are_sent(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.update({key: value for key, value in self.headers.items()})
                body = json.dumps({"bindings": []}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        api = bridge.BatonAPI(
            "http://127.0.0.1:%d" % server.server_address[1], "sekret",
            headers={"X-Auth-Request-Email": "kigawa@example.com",
                     "X-Forwarded-Email": "kigawa@example.com"})
        self.assertEqual([], api.bindings())
        self.assertEqual("sekret", seen.get("X-Prompt-Token"))
        self.assertEqual("kigawa@example.com", seen.get("X-Auth-Request-Email"))
        self.assertEqual("kigawa@example.com", seen.get("X-Forwarded-Email"))

    def test_load_config_falls_back_to_defaults(self):
        tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(tmp.cleanup)
        config = bridge.load_config(Path(tmp.name) / "なし.json")
        self.assertEqual("http://127.0.0.1:8788", config["batonURL"])
        self.assertEqual("/baton", config["commandPrefix"])

        path = Path(tmp.name) / "config.json"
        path.write_text(json.dumps({"batonURL": "http://baton:8788",
                                    "pollSeconds": 10}), encoding="utf-8")
        config = bridge.load_config(path)
        self.assertEqual("http://baton:8788", config["batonURL"])
        self.assertEqual(10, config["pollSeconds"])
        # 設定に無い項目は既定のまま
        self.assertEqual("/baton", config["commandPrefix"])


class EventStreamTest(unittest.TestCase):
    """baton の SSE（/integrations/events）の読み方。"""

    def _serve(self, body, status=200, content_type="text/event-stream"):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen["path"] = self.path
                seen["headers"] = {k: v for k, v in self.headers.items()}
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        api = bridge.BatonAPI("http://127.0.0.1:%d" % server.server_address[1],
                              "sekret", headers={"X-Auth-Request-Email": "a@b"})
        return api, seen

    def test_reset_and_event_are_parsed(self):
        body = (b"event: reset\ndata: {\"seq\": 3}\n\n"
                b"id: 4\nevent: message.created\n"
                b"data: {\"sessionID\": \"ses_x\"}\n\n"
                b": keepalive\n\n")
        api, seen = self._serve(body)
        events = list(api.event_stream(None))
        self.assertEqual(["open", "reset", "message.created"],
                         [e.get("type") for e in events])
        self.assertEqual({"seq": 3}, events[1]["data"])
        self.assertEqual(4, events[2]["id"])
        self.assertEqual("ses_x", events[2]["data"]["sessionID"])
        # 初回は since を付けない（baton が reset を返す位置）
        self.assertEqual("/integrations/events", seen["path"])
        self.assertEqual("sekret", seen["headers"].get("X-Prompt-Token"))
        self.assertEqual("a@b", seen["headers"].get("X-Auth-Request-Email"))

    def test_cursor_is_sent_as_since(self):
        api, seen = self._serve(b"")
        list(api.event_stream(7))
        self.assertEqual("/integrations/events?since=7", seen["path"])
        # 0 は「0 まで読んだ」。省略（初回）と区別するため必ず付ける。
        api, seen = self._serve(b"")
        list(api.event_stream(0))
        self.assertEqual("/integrations/events?since=0", seen["path"])
        api, seen = self._serve(b"")
        list(api.event_stream(None))
        self.assertEqual("/integrations/events", seen["path"])

    def test_error_response_raises(self):
        api, _seen = self._serve(b'{"error": "unauthorized"}', status=401,
                                 content_type="application/json")
        with self.assertRaises(bridge.BatonError) as caught:
            list(api.event_stream(None))
        self.assertEqual(401, caught.exception.status)
        self.assertIn("unauthorized", str(caught.exception))

    def test_stop_ends_the_stream(self):
        api, _seen = self._serve(b"id: 1\nevent: session.status\n"
                                 b"data: {}\n\n" * 3)
        stopped = {"value": False}

        def stop():
            return stopped["value"]

        seen = []
        for event in api.event_stream(None, stop=stop):
            seen.append(event)
            if event.get("type") == "session.status":
                stopped["value"] = True
        # open の直後に打ち切られる（残りは読まない）
        self.assertEqual(["open", "session.status"],
                         [e.get("type") for e in seen])


class EventCursorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state.json"

    def test_cursor_persists_across_restart(self):
        state = bridge.BridgeState(self.path)
        self.assertEqual(0, state.last_event_id())
        state.set_last_event_id(42)
        # 再起動しても再開位置が戻る
        again = bridge.BridgeState(self.path)
        self.assertEqual(42, again.last_event_id())
        again.set_last_event_id(43)
        self.assertEqual(43, bridge.BridgeState(self.path).last_event_id())

    def test_bad_cursor_is_ignored(self):
        state = bridge.BridgeState(self.path)
        state.set_last_event_id("x")
        self.assertEqual(0, state.last_event_id())

    def test_binding_for_session(self):
        baton = FakeBaton()
        baton.messages_data["ses_a"] = []
        core = bridge.BridgeCore(baton, bridge.BridgeState(self.path),
                                 log=lambda _text: None)
        core.link("111111111111111111", "ses_a")
        self.assertEqual("111111111111111111",
                         core.binding_for_session("ses_a")["channelID"])
        self.assertIsNone(core.binding_for_session("ses_gone"))


class SyncErrorTest(unittest.TestCase):
    def test_messages_error_propagates(self):
        tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(tmp.cleanup)
        baton = FakeBaton()
        core = bridge.BridgeCore(baton, bridge.BridgeState(Path(tmp.name) / "s.json"),
                                 log=lambda _text: None)
        binding = {"channelID": "111111111111111111", "sessionID": "ses_gone"}
        with self.assertRaises(bridge.BatonError):
            core.sync(binding)


class DiscordAdapterTest(unittest.TestCase):
    """discord.py が入っている環境だけで、コマンドの配線を確かめる。"""

    def test_run_bot_registers_baton_commands(self):
        try:
            import discord
        except ImportError:
            self.skipTest("discord.py が入っていない")
        tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(tmp.cleanup)
        core, _baton, _state = make_core(tmp=tmp.name)
        captured = []
        original_run = discord.Client.run

        def fake_run(self, token, *args, **kwargs):
            captured.append((self, token))

        discord.Client.run = fake_run
        try:
            bridge.run_bot(core, {"token": "dummy-token"}, log=lambda _text: None)
        finally:
            discord.Client.run = original_run

        self.assertEqual(1, len(captured))
        client, token = captured[0]
        self.assertEqual("dummy-token", token)
        # ツリーは Client に無く state 側に入る（discord.py 2.7）
        tree = getattr(client, "tree", None) or client._connection._command_tree
        self.assertIsNotNone(tree, "コマンドツリーが無い")
        group = tree.get_command("baton")
        self.assertIsNotNone(group, "スラッシュコマンドの /baton グループが無い")
        names = sorted(getattr(item, "name", item) for item in group.commands)
        self.assertEqual(["link", "model", "new", "provider", "status",
                          "unlink"], names)

    def test_run_bot_requires_token(self):
        try:
            import discord  # noqa: F401
        except ImportError:
            self.skipTest("discord.py が入っていない")
        tmp = tempfile.TemporaryDirectory(prefix="discord-bridge-")
        self.addCleanup(tmp.cleanup)
        core, _baton, _state = make_core(tmp=tmp.name)
        with self.assertRaises(SystemExit):
            bridge.run_bot(core, {"token": ""}, log=lambda _text: None)


if __name__ == "__main__":
    unittest.main()
