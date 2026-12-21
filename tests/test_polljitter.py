"""ポーリングのジッター（v0.10.494）。

`POLL_INTERVAL_MS = 1500` の固定周期だと、複数のタブ・端末が同じタイミングで
揃い、上流に同時到着して応答が遅くなる。実測（2026-12-22 02:11-02:22、Pod 6h）:
- 同一秒に `/messages` が **10回・16回・25回** と集中（5回以上が166秒）
- 最大 **20.7秒** の遅延、同一秒に 200 と 500 が返る

起動時に0〜1周期のジッターを入れて分散する。タイマー本体は `runPolling` に
分けて、中身のインデントを変えずに済ませている。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class PollJitterTest(unittest.TestCase):
    def test_jitter_before_first_tick(self):
        # 起動直後に即 setIntervall せず、0〜1周期の待ちを入れる。
        idx = SOURCE.index("function startPolling()")
        block = SOURCE[idx:idx + 900]
        self.assertIn("Math.floor(Math.random() * POLL_INTERVAL_MS)", block)
        self.assertIn("state.pollJitter = setTimeout(", block)
        self.assertIn("runPolling(startedAt, ticks);", block)

    def test_timer_body_is_a_function(self):
        # 中身を関数に分け、インデントを変えずにジッターだけ足す。
        self.assertIn("function runPolling(startedAt, ticks0) {", SOURCE)
        idx = SOURCE.index("function runPolling(startedAt, ticks0) {")
        self.assertIn("state.poll = setInterval(async () => {", SOURCE[idx:idx + 400])

    def test_jitter_timer_is_cleared_on_selection_change(self):
        # 会話を切り替えてタイマーを止めるとき、待ち時間のタイマーも消す
        #（消さないと停止後もポーリングが再開される）。
        idx = SOURCE.index("function clearSelection(opts) {")
        block = SOURCE[idx:idx + 400]
        self.assertIn("clearTimeout(state.pollJitter)", block)

    def test_journal_counts_same_second_bursts(self):
        # 効果測定: 同一秒の同時リクエスト数を数える。
        src = (ROOT / "scripts" / "audit-journal.py").read_text(encoding="utf-8")
        self.assertIn("per_second", src)
        self.assertIn("同一秒の同時リクエスト", src)
        # 日時は ACCESS_RE で取る（ポーリングの同期検出のため）。
        self.assertIn(r"(\d{2}/\w{3}/\d{4} \d{2}:\d{2}:\d{2})", src)


if __name__ == "__main__":
    unittest.main()
