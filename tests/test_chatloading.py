import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ChatLoadingTest(unittest.TestCase):
    def test_loadbar_present(self):
        self.assertIn('id="chat-loadbar"', SOURCE)
        self.assertIn("会話を読み込み中…", SOURCE)
        self.assertIn("function setChatLoading(on, delayMs)", SOURCE)
        self.assertIn("@keyframes batonspin", SOURCE)
        # 動きを減らす設定を尊重する。
        self.assertIn("prefers-reduced-motion", SOURCE)

    def test_only_user_loads_show_bar(self):
        # ポーリングの loadMessages() では出さず、セッション切替など明示時だけ出す。
        self.assertIn("const showLoading = !!(opts && opts.loading);", SOURCE)
        self.assertIn("loading: true", SOURCE)
        self.assertIn("return await loadMessagesInner(opts);", SOURCE)

    def test_hidden_when_chat_hidden(self):
        self.assertIn("if (!logVisible()) setChatLoading(false);", SOURCE)
        self.assertIn("setChatLoading(false);", SOURCE)


if __name__ == "__main__":
    unittest.main()
