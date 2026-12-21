"""journal 監査（scripts/audit-journal.py）の検証。

利用統計（usage）が「何を押したか」を見るのに対し、こちらは「サーバーがどう
動いているか」を見る。467 で手動でやっていた切り分け（tail=1 の有無＝閲覧、
POST /usage の有無＝操作、状態コード、遅いリクエスト）を自動化した。

実測（2026-12-21、Pod 24h）: アクセス452件のうち **503(waking) が270件=60%**、
コールドスタート288回、遅いリクエスト112件（`/messages` が106回・最大12.0秒）。
"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit-journal.py"

SPEC = importlib.util.spec_from_file_location("audit_journal", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

POD_LINES = [
    '21/Dec/2026 21:04:54 "GET /sessions?limit=50&archived=false HTTP/1.1" 200 -',
    '21/Dec/2026 21:04:55 "GET /messages?sessionID=ses_x&limit=15&tail=1 HTTP/1.1" 200 - (5.1s 遅い)',
    '21/Dec/2026 21:04:56 "GET /messages?sessionID=ses_x&limit=15&tail=1 HTTP/1.1" 304 -',
    '21/Dec/2026 21:04:57 "POST /usage HTTP/1.1" 200 -',
    '21/Dec/2026 21:04:58 "GET /health HTTP/1.1" 503 -',
    'baton coldstart: infra (opencode-backend-infra) を停止しました（30分アイドル）',
]
HOST_LINES = [
    "Dec 21 17:05:30 main baton[4085282]: 21/Dec/2026 17:05:30 "
    '"GET /peek?sessionID=ses_y HTTP/1.1" 200 - (2.1s 遅い)',
    "Dec 21 17:05:31 main baton[4085282]: Traceback (most recent call last):",
]


class AuditJournalTest(unittest.TestCase):
    def test_parse_pod_format(self):
        r = MOD.parse(POD_LINES)
        # 200 は sessions / messages / POST /usage の3件。
        self.assertEqual(r["status"][200], 3)
        self.assertEqual(r["status"][304], 1)
        self.assertEqual(r["status"][503], 1)
        self.assertEqual(r["tail_polls"], 2)      # tail=1 が2件
        self.assertEqual(r["usage_posts"], 1)     # POST /usage が1件
        self.assertEqual(r["coldstarts"], 1)
        self.assertEqual(len(r["slow"]), 1)
        self.assertEqual(r["slow"][0][0], 5.1)

    def test_parse_strips_host_prefix(self):
        # ホストの journalctl は接頭辞が付くので、正規表現に載らないように除去する。
        r = MOD.parse(HOST_LINES)
        self.assertEqual(sum(r["status"].values()), 1)
        self.assertEqual(r["status"][200], 1)
        self.assertEqual(len(r["errors"]), 1)

    def test_cutoff_of_slow(self):
        # 1.0秒未満は「遅い」に数えない。
        r = MOD.parse(['21/Dec/2026 21:04:54 "GET /health HTTP/1.1" 200 - (0.4s 遅い)'])
        self.assertEqual(r["slow"], [])

    def test_triage_message(self):
        # 467 の切り分け（usage 停止時の判定）が文言で出る。
        self.assertIn("tail=1", MOD.__doc__)
        self.assertIn("POST /usage", MOD.__doc__)
        self.assertIn("UI 未使用", MOD.__doc__)


if __name__ == "__main__":
    unittest.main()
