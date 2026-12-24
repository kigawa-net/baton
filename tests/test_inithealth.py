import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class InitHealthTest(unittest.TestCase):
    def test_health_does_not_block_initial_session_list(self):
        # /health は backend が寝ていると最大4秒かかる（48時間で717回が1秒超）。
        # 起動時の一覧表示・自動選択を待たせないよう、完了を待たずに投げる。
        idx = SOURCE.index("(async function init()")
        block = SOURCE[idx:idx + 2500]
        self.assertIn("safe(loadHealth);", block)
        self.assertNotIn("await safe(loadHealth);", block)
        self.assertLess(block.index("safe(loadHealth);"), block.index("await safe(async () => loadSessions(true));"))

    def test_health_still_loads_on_click(self):
        self.assertIn('$("health").onclick = () => { loadHealth(); loadUsageBadge(); };', SOURCE)


if __name__ == "__main__":
    unittest.main()
