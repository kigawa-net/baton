import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- session list UX (shared, testable) ---"
END = "// --- /session list UX ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class SessionListUXTest(unittest.TestCase):
    def test_helpers(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("count-same", filterCountText(5, 5), "5件");
check("count-part", filterCountText(2, 5), "2件 / 全5件");
check("count-zero", filterCountText(0, 0), "");
check("kind-search", listEmptyKind(5, true, false, false), "search");
check("kind-unread", listEmptyKind(5, false, false, true), "unread");
check("kind-running", listEmptyKind(5, false, true, false), "running");
check("kind-none", listEmptyKind(0, false, false, false), "none");
check("text-search", listEmptyText("search"), "条件に合うセッションがありません");
check("text-search-query", listEmptyText("search", "  infra "), "「infra」に一致するセッションがありません");
check("text-search-blank", listEmptyText("search", "   "), "条件に合うセッションがありません");
check("has-filter", hasListFilter(true, false, false), true);
check("has-nofilter", hasListFilter(false, false, false), false);
check("header", projectHeaderLabel("P", 3, 1, 2), "P (3件)、未読 1件、実行中 2件");
check("header-pending", projectHeaderLabel("P", 3, 1, 2, 1, 2), "P (3件)、未読 1件、実行中 2件、回答待ち 2件、下書き 1件");
check("header-pending-only", projectHeaderLabel("P", 1, 0, 0, 0, 1), "P (1件)、回答待ち 1件");
console.log("sessionlist-ux OK");
'''
        # sessionAriaLabel / filterCountText は fmtTime / shortDir に依存するため
        # スタブを与えて評価する。
        script = "function fmtTime(ms){return 'X';}\nfunction shortDir(d){return 'd';}\n" + script
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sessionlist-ux OK", result.stdout)


class SessionListWiringTest(unittest.TestCase):
    def test_wiring(self):
        # 検索クリア・件数・空状態・a11y の配線があること。
        self.assertIn('id="search-clear"', SOURCE)
        self.assertIn('id="filter-count"', SOURCE)
        self.assertIn("function clearListFilters", SOURCE)
        self.assertIn("条件をクリア", SOURCE)
        # 空状態に検索語を出して、何で絞って0件か分かるようにする。
        self.assertIn('listEmptyText(kind, $("search").value)', SOURCE)
        self.assertIn('role", "button"', SOURCE)
        # プロジェクト見出しの aria-label に回答待ちも含める。
        self.assertIn("projectHeaderLabel(group.name, group.sessions.length, unread, running, draftCount, pendingCount)", SOURCE)
        self.assertIn('aria-expanded', SOURCE)
        self.assertIn('aria-label", sessionAriaLabel', SOURCE)
        self.assertIn('aria-current', SOURCE)
        # プロジェクト見出しの未読・実行中は件数の表示だけにし、絞り込みボタンにはしない。
        self.assertIn('const ubadge = document.createElement("span");', SOURCE)
        self.assertIn('ubadge.className = "ubadge";', SOURCE)
        self.assertIn('const rbadge = document.createElement("span");', SOURCE)
        self.assertIn('rbadge.className = "rbadge";', SOURCE)
        self.assertNotIn("未読のみに絞り込む", SOURCE)
        self.assertNotIn("実行中のみに絞り込む", SOURCE)


if __name__ == "__main__":
    unittest.main()
