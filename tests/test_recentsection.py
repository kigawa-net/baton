import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class RecentSectionRemovalTest(unittest.TestCase):
    def test_removed(self):
        # 「最新」セクションは追加（v0.10.339）から7日間でクリック0回だったため削除（v0.10.514）。
        # フラット表示（305回）とプロジェクト表示が使われている。
        self.assertNotIn('id: "__recent"', SOURCE)
        self.assertNotIn("RECENT_SESSIONS_MAX", SOURCE)
        self.assertNotIn("function recentSessions(", SOURCE)
        self.assertNotIn("ui:recent-select", SOURCE)
        self.assertNotIn("const dup = group.id", SOURCE)
        self.assertIn("function sortSessionsVisible(sessions, flagFn)", SOURCE)


if __name__ == "__main__":
    unittest.main()
