import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- message text (shared, testable) ---"
END = "// --- /message text ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class MessageTextTest(unittest.TestCase):
    def test_message_text_of(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("plain", messageTextOf(null, { text: "hello" }), "hello");
check("empty", messageTextOf(null, {}), "");
check("qgroup", messageTextOf([
  { header: "A", text: "1" },
  { header: null, text: "2" },
], { text: "ignored" }), "【A】\n1\n\n2");
console.log("msgtext OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("msgtext OK", result.stdout)


class MsgInsertWiringTest(unittest.TestCase):
    def test_insert_button_next_to_copy(self):
        # コピーと「入力へ」は同じ全文（messageTextOf）を使う。
        self.assertIn('const fullText = messageTextOf(qgroup, message);', SOURCE)
        self.assertIn('copy.onclick = () => copyMessage(fullText, copy);', SOURCE)
        self.assertIn('insert.textContent = "入力へ";', SOURCE)
        self.assertIn('usageRecord(localStorage, "ui:msg-insert");', SOURCE)
        self.assertIn('insertIntoComposer(fullText, insert);', SOURCE)

    def test_insert_into_composer_appends_raw_text(self):
        # 引用（> と切り詰め）と違い、全文をそのまま入力欄に追加する。
        idx = SOURCE.index("function insertIntoComposer")
        block = SOURCE[idx:idx + 900]
        self.assertIn('ta.value = next;', block)
        self.assertIn('全文を入力欄に入れました', block)
        self.assertIn('dispatchEvent(new Event("input"));', block)

    def test_usage_labels(self):
        self.assertIn('"ui:msg-insert": "発言を入力欄へ"', SOURCE)
        self.assertIn('"ui:recent-select": "最新から選択"', SOURCE)

    def test_recent_section_measured(self):
        # 「最新」経由の選択は別キーで数える（フラット切替の代替効果の検証用）。
        self.assertIn('if (group.id === "__recent") {', SOURCE)
        self.assertIn('usageRecord(localStorage, "ui:recent-select");', SOURCE)


if __name__ == "__main__":
    unittest.main()
