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
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit-usage.py"


def run_audit(labels_extra=""):
    """usage.json を1件だけ持って audit-usage.py を実行し、標準出力を返す。"""
    with tempfile.TemporaryDirectory() as td:
        usage = Path(td) / "usage.json"
        # ui:send だけ記録して、他のラベルキーを0回にする。
        usage.write_text(
            json.dumps([{"t": 1797800000000, "k": "ui:send"}]), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(usage), "--baton", str(ROOT / "baton")],
            capture_output=True, text=True,
        )
    if proc.returncode != 0:
        raise AssertionError(f"audit-usage.py が失敗: {proc.stderr}")
    return proc.stdout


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


if __name__ == "__main__":
    unittest.main()
