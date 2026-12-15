import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class CreateEnterTest(unittest.TestCase):
    def test_enter_creates_session(self):
        idx = SOURCE.index('$("new-title").addEventListener("keydown"')
        block = SOURCE[idx:idx + 500]
        self.assertIn('event.key === "Enter"', block)
        self.assertIn("event.isComposing", block)
        self.assertIn("createSession();", block)
        # 変換確定の Enter では作らない（keyCode 229 も見る）。
        self.assertIn("event.keyCode !== 229", block)
        self.assertIn('placeholder="名前（任意）" title="Enter で作成"', SOURCE)


if __name__ == "__main__":
    unittest.main()
