"""scripts/audit-usage.py の0回リストの切り分けを検証する。

「0回＝削除候補」は、初期状態で disabled のボタン（条件が揃うまで押せない）だと
当てにならない。2026-12-21 の監査で、`ui:inbox`（送信待ち）が
送信キューが常に空（`{"queue": []}`）のため 18日間0回だったことが分かり、
「使えるのに使われない」と区別できるようにした。
"""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit-usage.py"


def run_audit_at(t_ms):
    """指定時刻の usage を1件持って audit-usage.py を実行し、標準出力を返す。"""
    with tempfile.TemporaryDirectory() as td:
        usage = Path(td) / "usage.json"
        usage.write_text(json.dumps([{"t": t_ms, "k": "ui:send"}]), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(usage), "--baton", str(ROOT / "baton")],
            capture_output=True, text=True,
        )
    if proc.returncode != 0:
        raise AssertionError(f"audit-usage.py が失敗: {proc.stderr}")
    return proc.stdout


def run_audit():
    """usage.json を1件だけ持って audit-usage.py を実行し、標準出力を返す。"""
    return run_audit_at(1797800000000)


class AuditDisabledTest(unittest.TestCase):
    def test_gated_button_is_marked(self):
        # 初期 disabled のボタンは、条件が揃うまで押せないという印を付ける。
        out = run_audit()
        line = next(l for l in out.splitlines() if "ui:inbox" in l)
        self.assertIn("初期 disabled", line)
        self.assertIn("送信待ち", line)

    def test_ungated_button_is_not_marked(self):
        # 初期 disabled でないキーには印を付けない（真の削除候補と区別する）。
        out = run_audit()
        line = next(l for l in out.splitlines() if "ui:undo" in l)
        self.assertNotIn("初期 disabled", line)

    def test_zero_count_wording(self):
        # usage の窓が全記録のため、"窓内0回" より "usage 全体で0回" が正確。
        out = run_audit()
        self.assertIn("usage 全体で0回", out)
        self.assertNotIn("窓内0回", out)

    def test_disabled_detector_finds_button(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import importlib.util
        spec = importlib.util.spec_from_file_location("audit_usage", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        gated = mod.disabled_buttons(ROOT / "baton")
        self.assertIn("inbox", gated)
        # undo は動的生成のため HTML に初期 disabled の記述が無い。
        self.assertNotIn("undo", gated)

    def test_limit_is_read_from_baton(self):
        # 上限は baton の USAGE_LOG_MAX から読む（ハードコードしない）。
        sys.path.insert(0, str(SCRIPT.parent))
        import importlib.util
        spec = importlib.util.spec_from_file_location("audit_usage", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.usage_limit(ROOT / "baton"), 10000)

    def test_narrow_window_warns(self):
        # 窓の開始が FOCUS_DAYS(8日)より新しい＝古い記録が上限で落ちた可能性。
        # 落ちた後の「0回」判定は低頻度機能を誤って削除候補にするので使えない。
        now_ms = int(time.time() * 1000)
        out = run_audit_at(now_ms - 6 * 86400 * 1000)  # 6日前
        self.assertIn("窓の開始", out)
        self.assertIn("0回の判定は使えない", out)

    def test_normal_window_does_not_warn(self):
        # 9日前なら窓の開始として正常（警告が出ない）。
        now_ms = int(time.time() * 1000)
        out = run_audit_at(now_ms - 9 * 86400 * 1000)
        self.assertNotIn("窓の開始", out)

    def test_hourly_breakdown(self):
        # 利用が深夜に集中している（実測 2026-12-21: 深夜0-5時が39%で最多、
        # ピーク02時682件、06時は0件）。UI を足すなら、どの時間帯の人が
        # 見るのかを先に分かるようにする（v0.10.489）。
        out = run_audit()
        self.assertIn("時間帯別（JST", out)
        self.assertIn("ピーク", out)
        # 3区分（深夜/日中/夜）の合計が出る。
        for part in ("深夜0-5時", "日中6-17時", "夜18-23時"):
            self.assertIn(part, out)

    def test_night_skew_reported(self):
        # 深夜0-5時に偏った操作（深夜割合65%以上・30件以上）を出す。
        # 実測（2026-12-21、7052件）: ui:flat 79%、ui:q-answer 78%、
        # ui:sched-open 80% が上位で、深夜と日中で表示を使い分けている。
        # 1件だけの usage では30件未満なので「無し」が出る（ロジックの存在確認）。
        out = run_audit()
        self.assertIn("深夜0-5時に偏", out)
        self.assertIn("深夜率65%以上・30件以上", out)


if __name__ == "__main__":
    unittest.main()
