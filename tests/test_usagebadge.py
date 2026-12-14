import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class UsageBadgeTest(unittest.TestCase):
    def test_opens_usage_tab(self):
        # バッジは利用上限の表示なので、押したら「利用状況」タブを開く。
        self.assertIn('$("usage-badge").onclick = () => openConfig("usage");', SOURCE)


if __name__ == "__main__":
    unittest.main()
