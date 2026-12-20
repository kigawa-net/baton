import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
POLL_START = "// --- polling (shared, testable) ---"
POLL_END = "// --- /polling ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class PollTest(unittest.TestCase):
    def test_expiry(self):
        block = SOURCE[SOURCE.index(POLL_START) + len(POLL_START):SOURCE.index(POLL_END)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual); process.exit(1); }
}
check("interval", POLL_INTERVAL_MS, 1500);
check("deadline", POLL_DEADLINE_MS, 3600000);
check("idle-every", IDLE_POLL_EVERY, 10);
check("running", shouldPollFetch(1, true), true);
check("idle-skip", shouldPollFetch(1, false), false);
check("idle-fetch", shouldPollFetch(10, false), true);
check("idle-0", shouldPollFetch(0, false), true);
check("fresh", pollExpired(1000, 2000), false);
check("boundary", pollExpired(0, 3600000), false);
check("expired", pollExpired(0, 3600001), true);
console.log("poll OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("poll OK", result.stdout)


if __name__ == "__main__":
    unittest.main()


class PollFreshnessTest(unittest.TestCase):
    def test_list_poll_is_five_seconds(self):
        # 一覧はサーバー側で20秒キャッシュ（SESSIONS_CACHE_TTL）されているので、
        # 取り直しを短くしても上流負荷は増えない。15秒だと実行中のバッジ・
        # 未読・アーカイブ件数が5秒単位でずれていた（v0.10.472）。
        self.assertIn(
            "loadSessions(true); }, 5000);", SOURCE)
        self.assertNotIn("loadSessions(true); }, 15000);", SOURCE)

    def test_running_detected_from_list(self):
        # メッセージのポーリングは messageRunning が false のあいだ 10回に1回
        # （15秒）しか取らない。一覧の active が分かればその場で実行中にできる。
        idx = SOURCE.index("async function loadSessions(quiet)")
        block = SOURCE[idx:idx + 1200]
        self.assertIn(
            "if (fresh && fresh.active && !isPendingQ(fresh.id)) state.messageRunning = true;",
            block)
