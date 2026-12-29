import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_peek_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_peek_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}


class PeekTextTest(unittest.TestCase):
    def test_user_text(self):
        self.assertEqual(mod.message_peek_text({"type": "user", "text": "  hello\n world "}), "hello world")

    def test_user_payload(self):
        self.assertEqual(mod.message_peek_text({"type": "user", "payload": {"text": "hi there"}}), "hi there")

    def test_assistant_prefers_text(self):
        message = {"type": "assistant", "content": [
            {"type": "text", "text": "line1\nline2"},
            {"type": "tool", "name": "shell"},
        ]}
        self.assertEqual(mod.message_peek_text(message), "line1 line2")

    def test_assistant_tools(self):
        message = {"type": "assistant", "content": [
            {"type": "tool", "name": "shell"},
            {"type": "tool", "name": "read"},
        ]}
        self.assertEqual(mod.message_peek_text(message), "（ツール: shell, read）")

    def test_empty(self):
        self.assertEqual(mod.message_peek_text({"type": "assistant", "content": []}), "")
        self.assertEqual(mod.message_peek_text(None), "")
        self.assertEqual(mod.message_peek_text({"type": "idle"}), "")


class PeekWiringTest(unittest.TestCase):
    def test_route_and_ui(self):
        self.assertIn('"/peek": lambda', SOURCE)
        self.assertIn("def session_peek", SOURCE)
        self.assertIn("def message_peek_text", SOURCE)
        self.assertIn('id="peek"', SOURCE)
        self.assertIn("showPeek", SOURCE)
        self.assertIn("hidePeek", SOURCE)
        self.assertIn("/peek?sessionID=", SOURCE)
        # 応答を待つ間に要点を先出しし、空の応答では要点を消さない（v0.10.535）。
        self.assertIn("lastMessageSnippet(state.msgCache, session.id, 120)", SOURCE)
        self.assertIn('{text: hint, role: "", at: null, hint: true}', SOURCE)
        # 空の応答でも要点をキャッシュし、再描画のたびに /peek を叩き直さない（v0.10.595）。
        self.assertIn('if (data && data.text === "" && hint) {', SOURCE)
        self.assertIn("peekCache[session.id] = {", SOURCE)
        self.assertIn("if (role) metaParts.push(role);", SOURCE)


if __name__ == "__main__":
    unittest.main()
