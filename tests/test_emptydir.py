import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class EmptyStateDirTest(unittest.TestCase):
    def test_empty_chat_shows_directory(self):
        # まだ発言が無いとき、作業ディレクトリが分かるようにする（/run の基準にもなる）。
        idx = SOURCE.index('item.key === "__empty"')
        block = SOURCE[idx:idx + 700]
        self.assertIn("作業ディレクトリ: ", block)
        self.assertIn("/run もここが基準になります", block)

    def test_sig_includes_directory(self):
        # セッションを移動したら、空表示のディレクトリも描き直す。
        idx = SOURCE.index("const sig = messagesSig(messages, active, state.messageLimit)")
        block = SOURCE[idx:idx + 400]
        self.assertIn('"|dir:" + ((state.current && state.current.directory) || "")', block)


if __name__ == "__main__":
    unittest.main()
