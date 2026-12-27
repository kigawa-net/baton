import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class WakeFeedbackTest(unittest.TestCase):
    def test_wake_reports_progress_and_usage(self):
        # 起動は数十秒かかることがあるため、ステータスで状態を出す。
        # 併せてサーバー側にも使用を記録する（これまでは端末内だけだった）。
        idx = SOURCE.index('$("offline-wake").onclick')
        block = SOURCE[idx:idx + 300]
        self.assertIn('usageRecordServer("ui:session-wake");', block)
        self.assertIn("startWake();", block)
        fn = SOURCE[SOURCE.index("function startWake()"):]
        fn = fn[:fn.index("\nfunction maybeAutoWake")]
        self.assertIn("pod を起動しています…", fn)
        self.assertIn("setOfflineWaking(true);", fn)
        # 自動起動のタイマーが残っていても二重起動しない（v0.10.537）。
        self.assertIn("if (state.autoWakeTimer) { clearTimeout(state.autoWakeTimer); state.autoWakeTimer = null; }", fn)
        self.assertIn("if (state.wakeFor === sid) return Promise.resolve();", fn)
        self.assertIn("if (state.autoWoke) delete state.autoWoke[sid];", fn)

    def test_auto_wake_without_cache(self):
        # 保存が無い停止中セッションは選ぶだけで起こす（連続クリック対策で400ms待つ）。
        self.assertIn("const AUTO_WAKE_DELAY_MS = 400;", SOURCE)
        idx = SOURCE.index("if (tail.offline) {")
        block = SOURCE[idx:idx + 240]
        self.assertIn("if (snippetChanged) renderSessions();", block)
        self.assertIn("maybeAutoWake(tail);", block)
        self.assertIn("return;", block)
        self.assertIn('usageRecordServer("ui:session-auto-wake");', SOURCE)
        self.assertIn('"ui:session-auto-wake": "停止中のpodを自動で起こす",', SOURCE)
        fn = SOURCE[SOURCE.index("function maybeAutoWake(data)"):]
        fn = fn[:fn.index('$("offline-wake").onclick')]
        self.assertIn("if (!data || !data.offline || data.waking || data.cachedAt || data.gone) return;", fn)
        self.assertIn("if (state.autoWakeTimer) { clearTimeout(state.autoWakeTimer); state.autoWakeTimer = null; }", fn)
        self.assertIn("state.current.id !== sid", fn)

    def test_polling_does_not_stack(self):
        # 起動中にポーリングが重なって api() の10分リトライを並列に増やさない。
        idx = SOURCE.index("const runningOnly")  # 存在確認のためだけ
        self.assertGreater(idx, 0)
        poll = SOURCE[SOURCE.index("function runPolling("):]
        poll = poll[:poll.index("\nasync function loadShortcuts")]
        self.assertIn("if (state.pollBusy) return;", poll)
        self.assertIn("state.pollBusy = true;", poll)
        self.assertIn("finally { state.pollBusy = false; }", poll)
        self.assertIn("{noWakeRetry: true}", SOURCE)
        self.assertIn("const noWakeRetry = !!(options && options.noWakeRetry);", SOURCE)
        self.assertIn("delete fetchOpts.noWakeRetry;", SOURCE)


if __name__ == "__main__":
    unittest.main()
