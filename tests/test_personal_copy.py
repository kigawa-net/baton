import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- personal chat text (shared, testable) ---"
END = "// --- /personal chat text ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class PersonalChatTextTest(unittest.TestCase):
    def test_personal_chat_text(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("empty", personalChatText([]), "");
check("roles", personalChatText([
  { role: "user", text: "質問" },
  { role: "assistant", text: "回答" },
]), "あなた:\n質問\n\nPersonal Agent:\n回答");
check("skip-blank", personalChatText([
  { role: "assistant", text: "" },
  { role: "user", text: "  " },
  { role: "assistant", text: "ok" },
]), "Personal Agent:\nok");
console.log("personal-chattext OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("personal-chattext OK", result.stdout)


class PersonalCopyWiringTest(unittest.TestCase):
    def test_buttons_and_handlers(self):
        self.assertIn('id="personal-copy-chat"', SOURCE)
        self.assertIn(">チャットをコピー</button>", SOURCE)
        self.assertIn('copy.textContent = "コピー";', SOURCE)
        self.assertIn("personalCopyText(m.text || \"\", copy", SOURCE)
        self.assertIn("personalCopyChatBtn.onclick = personalCopyChat;", SOURCE)
        self.assertIn("\"チャットをコピーしました\"", SOURCE)
        self.assertIn("personalUI.messages = items || [];", SOURCE)
        self.assertIn("await copyText(text || \"\")", SOURCE)

    def test_copy_button_style(self):
        self.assertIn(".personal-chat-head { display:flex;", SOURCE)
        self.assertIn(".personal-msg .copybtn {", SOURCE)
        self.assertIn(".personal-msg-text { white-space:pre-wrap;", SOURCE)


if __name__ == "__main__":
    unittest.main()
