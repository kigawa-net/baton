import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


class RewindWiringTest(unittest.TestCase):
    def test_menu_button_and_dialog(self):
        # ︙メニューから開け、ダイアログで発言を選ぶ。
        self.assertIn(
            '<button id="rewind" class="secondary" disabled title="この会話を途中の発言の手前まで巻き戻す">巻き戻し</button>',
            SOURCE)
        self.assertIn('<dialog id="rewind-dialog">', SOURCE)
        self.assertIn('dialog#rewind-dialog:not([open]) { display:none; }', SOURCE)
        self.assertIn('dialog#rewind-dialog[open],', SOURCE)
        # セッションが無いときは押せない。
        self.assertIn('"rename", "archive", "rewind", "model"', SOURCE)

    def test_labels_match_actual_behavior(self):
        # OpenCode の revert は「選んだ発言とその先」を消し、手前だけ残す（実測:
        # A/B/C の3発言で B を選ぶと A だけ残る）。文言はそれに合わせる。
        self.assertIn(
            'label.textContent = "この発言の手前まで戻す: "', SOURCE)
        self.assertIn("選んだ発言と、その先を消します（手前の発言は残る）", SOURCE)
        # 「ここまで戻す」という、残る側を指す表現は残さない。
        self.assertNotIn('"ここまで戻す: "', SOURCE)

    def test_wiring(self):
        self.assertIn('$("rewind").onclick = openRewind;', SOURCE)
        self.assertIn('$("rewind-close").onclick', SOURCE)
        self.assertIn('$("rewind-commit").onclick = commitRewind;', SOURCE)
        self.assertIn('lockButton($("rewind-commit"), "巻き戻し中…")', SOURCE)
        # 使った操作は利用率の記録に残す。
        self.assertIn('for (const id of ["attach", "rewind", "reserve-toggle"', SOURCE)

    def test_stage_then_commit(self):
        # 戻るファイル一覧を出してから確定する二段構え。
        self.assertIn('async function stageRewind(messageID)', SOURCE)
        self.assertIn("/revert/stage", SOURCE)
        self.assertIn("/revert/commit", SOURCE)
        # やめるときは stage を消す（サーバーに残さない）。
        self.assertIn('async function cancelRewind()', SOURCE)
        self.assertIn('method: "DELETE"', extract("cancelRewind"))


@unittest.skipUnless(shutil.which("node"), "node is required")
class RewindGuardTest(unittest.TestCase):
    def test_running_blocks_rewind(self):
        script = extract("openRewind") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const statuses = [];
globalThis.setStatus = (t) => statuses.push(t);
globalThis.state = { current: { id: "s" } };
globalThis.isActiveNow = () => true;
let apiCalls = 0;
globalThis.api = async () => { apiCalls += 1; return {}; };
(async () => {
  await openRewind();
  check("status", statuses, ["実行中は巻き戻せません。停止してから行ってください"]);
  check("no-api", apiCalls, 0);
  console.log("rewindguard OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rewindguard OK", result.stdout)

    def test_commit_is_locked(self):
        # 確定の連打は1回しか通らない。
        script = extract("lockButton") + extract("commitRewind") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const els = {};
globalThis.$ = (id) => (els[id] = els[id] || { disabled: false, textContent: "" });
let closed = 0;
globalThis.document = { getElementById: () => ({ close: () => { closed += 1; } }) };
let rewindStaged = { ok: true };
globalThis.state = { current: { id: "s" } };
const calls = [];
globalThis.api = async (path) => { calls.push(path); return {}; };
globalThis.setStatus = () => {};
globalThis.fail = () => {};
globalThis.loadMessages = async () => {};
globalThis.loadSessions = async () => {};
(async () => {
  const first = commitRewind();
  const second = commitRewind();
  await first;
  await second;
  check("calls", calls, ["/sessions/s/revert/commit"]);
  check("closed", closed, 1);
  console.log("rewindlock OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rewindlock OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
