import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    )
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class LogBottomTest(unittest.TestCase):
    def test_away_detection(self):
        script = extract("logBottomAway") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const AT_BOTTOM_PX = 8;
// 最下部にいる → 非表示
check("bottom", logBottomAway(2000, 1900, 100), false);
check("bottom-tolerance", logBottomAway(2000, 1895, 100), false);
// 上にいる → 表示
check("scrolled-up", logBottomAway(2000, 500, 100), true);
check("top", logBottomAway(2000, 0, 100), true);
// 内容が画面に収まる（スクロール不能）→ 非表示
check("fits", logBottomAway(500, 0, 500), false);
console.log("logbottom OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("logbottom OK", result.stdout)

    def test_button_bound_to_log_and_composer(self):
        # ボタンはコンポーザの中に置く（#log が隠れるときはコンポーザも隠れるため）。
        self.assertIn('<button id="logbottom"', SOURCE)
        self.assertIn('$("logbottom").onclick', SOURCE)
        # スクロールのたびに位置も記憶する（パネルを開いて隠したあとも位置が残る）。
        # 自発操作なら保留中の移動指示も取り消す（開いた直後の「戻される」を防ぐ）。
        self.assertIn('$("log").addEventListener("scroll", () => { updateLogBottomBtn(); noteLogScroll($("log").scrollTop); });', SOURCE)


if __name__ == "__main__":
    unittest.main()
