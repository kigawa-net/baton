import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SchedDirtyTest(unittest.TestCase):
    def test_header_shows_name_and_dirty(self):
        self.assertIn('<span id="sched-edit-name" class="muted"></span>', SOURCE)
        self.assertIn('<span id="sched-dirty" class="muted" style="display:none">・未保存</span>', SOURCE)

    def test_dirty_tracks_form(self):
        self.assertIn("const schedState = { items: [], editing: null, saved: null };", SOURCE)
        self.assertIn("function schedFormDirty()", SOURCE)
        idx = SOURCE.index("function schedFormDirty()")
        block = SOURCE[idx:idx + 500]
        self.assertIn("JSON.stringify(schedFormValue()) !== schedState.saved", block)
        self.assertIn("function syncSchedDirty()", SOURCE)

    def test_discard_confirmation(self):
        # 未保存のまま別の予約へ移る・閉じるときは確認する。
        self.assertIn("function confirmDiscardSchedEdit(action)", SOURCE)
        idx = SOURCE.index("function editSchedule(id)")
        block = SOURCE[idx:idx + 500]
        self.assertIn('if (!confirmDiscardSchedEdit("破棄して移動しますか？")) return;', block)
        idx = SOURCE.index('$("sched-close").onclick')
        block = SOURCE[idx:idx + 300]
        self.assertIn('confirmDiscardSchedEdit("破棄して閉じますか？")', block)
        self.assertIn("clearSchedForm();", block)

    def test_snapshot_on_edit_and_save(self):
        idx = SOURCE.index("function editSchedule(id)")
        block = SOURCE[idx:idx + 2000]
        self.assertIn("schedState.saved = JSON.stringify(schedFormValue());", block)
        self.assertIn('$("sched-edit-name").textContent = item.name ? "· " + item.name : "";', block)
        # 保存したら未保存表示を消す。
        idx = SOURCE.index('await api("/schedules/" + schedState.editing, {method: "PATCH"')
        self.assertIn("syncSchedDirty();", SOURCE[idx:idx + 400])
        # 閉じるときは表示を片付ける。
        idx = SOURCE.index("function clearSchedForm()")
        block = SOURCE[idx:idx + 400]
        self.assertIn("schedState.saved = null;", block)
        self.assertIn('$("sched-edit-name").textContent = "";', block)

    def test_form_events_wired(self):
        self.assertIn('$("sched-detail").addEventListener("input", () => syncSchedDirty());', SOURCE)
        self.assertIn('$("sched-detail").addEventListener("change", () => syncSchedDirty());', SOURCE)


if __name__ == "__main__":
    unittest.main()
