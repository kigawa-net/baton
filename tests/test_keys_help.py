import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class KeysHelpTest(unittest.TestCase):
    def test_wiring(self):
        # ダイアログと ? キーで開く（一覧横の ? ボタンは v0.10.512 で削除）。
        self.assertNotIn('id="keys-open"', SOURCE)
        self.assertIn('id="keys-dialog"', SOURCE)
        self.assertIn('id="keys-close"', SOURCE)
        self.assertIn("function openKeysHelp()", SOURCE)
        self.assertNotIn('$("keys-open").onclick = openKeysHelp;', SOURCE)
        self.assertIn('$("keys-close").onclick', SOURCE)
        self.assertIn('event.key === "?"', SOURCE)
        self.assertIn("openKeysHelp();", SOURCE)
        self.assertIn('"ui:keys-help"', SOURCE)
        # 主なショートカットが一覧に出る。
        self.assertIn("<kbd>j / k</kbd>", SOURCE)
        self.assertIn("<kbd>Alt + ↑ / ↓</kbd>", SOURCE)
        self.assertIn("? でショートカット一覧", SOURCE)
        # v0.10.438 で削除した一覧検索の「/ で検索」を初回ヒントに残さない。
        self.assertNotIn("/ で検索", SOURCE)
        self.assertIn("会話内検索は Ctrl/⌘+F", SOURCE)
        self.assertIn('title="Enterで次へ・Shift+Enterで前へ・Escで閉じる"', SOURCE)
        self.assertIn("<kbd>Ctrl/⌘ + F</kbd>", SOURCE)

    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_opener_syntax(self):
        # DOM 依存のため実行はしないが、構文は node で確認する。
        start = SOURCE.index("function openKeysHelp()")
        depth, i = 0, SOURCE.index("{", start)
        while True:
            ch = SOURCE[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        code = "const document = null, $ = () => null;\n" + SOURCE[start:i + 1]
        script = (
            "const vm = require('vm');\n"
            "new vm.Script(%s);\nconsole.log('keys OK');\n" % repr(code)
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("keys OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
