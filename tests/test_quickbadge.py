import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class QuickBadgeTest(unittest.TestCase):
    def test_quick_list_shows_pending_and_schedule(self):
        # ⌘K の一覧でも、回答待ち・予約が分かるようにする（一覧と同じ記号）。
        idx = SOURCE.index("function renderQuickList()")
        block = SOURCE[idx:idx + 2600]
        self.assertIn('(isPendingQ(session.id) ? "❓ " : "")', block)
        self.assertIn('(isScheduledNow(session) ? " · 🕐 予約" : "")', block)
        self.assertIn('(isActiveNow(session) ? "▶ " : "")', block)
        self.assertIn('(unread ? "● " : "")', block)


if __name__ == "__main__":
    unittest.main()
