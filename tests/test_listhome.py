import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ListHomeEndTest(unittest.TestCase):
    def test_home_end_jump_in_list(self):
        idx = SOURCE.index('} else if (event.key === "Home" || event.key === "End") {')
        block = SOURCE[idx:idx + 900]
        self.assertIn("event.preventDefault();", block)
        self.assertIn('state.kbId = event.key === "Home" ? ids[0] : ids[ids.length - 1];', block)
        self.assertIn("paintKbActive();", block)
        # 会話欄・ファイル・ターミナルの上では奪わない。
        self.assertIn('event.target.closest("#log, #filebox, #termbox")', block)
        self.assertIn("<kbd>Home / End</kbd>", SOURCE)


if __name__ == "__main__":
    unittest.main()
