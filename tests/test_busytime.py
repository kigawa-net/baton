import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class BusyTimeRefreshTest(unittest.TestCase):
    def test_elapsed_in_list_keeps_updating(self):
        # 行の再描画がスキップされても「実行中 N分」が止まって見えないようにする。
        self.assertIn('busyEl.className = "busytime";', SOURCE)
        self.assertIn("busyEl.dataset.at = String(item.busy);", SOURCE)
        idx = SOURCE.index("function busytimeText(el)")
        block = SOURCE[idx:idx + 600]
        self.assertIn('"実行中 " + fmtElapsed(Date.now() - (Number(el.dataset.at) || 0))', block)
        idx = SOURCE.index("function refreshRelativeTimes(root)")
        block = SOURCE[idx:idx + 900]
        self.assertIn('scope.querySelectorAll(".busytime[data-at]")', block)
        self.assertIn("el.textContent = busytimeText(el);", block)

    def test_stalled_runs_show_no_response(self):
        # 固まった run（/active に残ったまま進捗が止まっているもの）は
        # 経過時間に「応答なし」を添えて出す。
        idx = SOURCE.index("function busytimeText(el)")
        block = SOURCE[idx:idx + 600]
        self.assertIn("dataset.stallat", block)
        self.assertIn("応答なし", block)


if __name__ == "__main__":
    unittest.main()
