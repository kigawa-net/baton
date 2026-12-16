import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class MetaIdCopyTest(unittest.TestCase):
    def test_header_id_is_clickable(self):
        idx = SOURCE.index("function updateHeader()")
        block = SOURCE[idx:idx + 3000]
        self.assertIn('idSpan.className = "metaid";', block)
        self.assertIn('idSpan.onclick = () => $("copyid").click();', block)
        # キーボードでもコピーできる。
        self.assertIn('idSpan.setAttribute("role", "button");', block)
        self.assertIn('idSpan.addEventListener("keydown"', block)

    def test_style(self):
        self.assertIn(".metaid { cursor:pointer; }", SOURCE)
        self.assertIn(".metaid:hover { color:var(--fg); text-decoration:underline; }", SOURCE)


if __name__ == "__main__":
    unittest.main()
