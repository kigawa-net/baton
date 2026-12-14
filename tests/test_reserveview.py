import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ReserveViewTest(unittest.TestCase):
    def test_scrolled_into_view(self):
        idx = SOURCE.index('$("reserve-toggle").onclick')
        block = SOURCE[idx:idx + 1200]
        self.assertIn('box.scrollIntoView({block: "nearest"})', block)


if __name__ == "__main__":
    unittest.main()
