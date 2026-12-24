import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class ListMetaTest(unittest.TestCase):
    def test_project_view_hides_redundant_directory(self):
        # プロジェクト表示では見出しと同じディレクトリを繰り返さず、行の要点に幅を回す
        # （v0.10.534。session-select 3499回。フラット表示ではディレクトリを残す）。
        self.assertIn(
            "const showDir = !group.directory || normDir(session.directory) !== normDir(group.directory);",
            SOURCE)
        idx = SOURCE.index("const showDir = !group.directory")
        block = SOURCE[idx:idx + 420]
        self.assertIn("if (showDir && dirLabel) {", block)
        self.assertIn("dirText.textContent = dirLabel;", block)
        # 要点の全文を行のツールチップで読めるようにする（表示は幅で省略されても見られる）。
        self.assertIn('meta.title = [snippet, costTitle(session)].filter(Boolean).join("\\n");', SOURCE)


if __name__ == "__main__":
    unittest.main()
