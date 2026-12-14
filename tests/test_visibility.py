import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class VisibilityRefreshTest(unittest.TestCase):
    def test_refresh_on_return(self):
        # 非表示中はポーリングを止めているため、戻ったら即取り直す。
        idx = SOURCE.index('document.addEventListener("visibilitychange"')
        block = SOURCE[idx:idx + 500]
        self.assertIn("if (document.hidden) return;", block)
        self.assertIn("loadSessions(true);", block)
        self.assertIn("if (state.current) loadMessages();", block)
        self.assertIn("loadUsageBadge();", block)


if __name__ == "__main__":
    unittest.main()
