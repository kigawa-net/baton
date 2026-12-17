import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- busy status (shared, testable) ---"
END = "// --- /busy status ---"

STUBS = (
    "const els = {};\n"
    "function $(id) { if (!els[id]) els[id] = { textContent: '' }; return els[id]; }\n"
    "const statuses = [];\n"
    "function setStatus(t) { statuses.push(t); els.status.textContent = t; stopBusyStatus(); }\n"
    "const pending = [];\n"
    "function setTimeout(fn, ms) { const h = { fn }; pending.push(h); return h; }\n"
    "function clearTimeout(h) { const i = pending.indexOf(h); if (i >= 0) pending.splice(i, 1); }\n"
    "let nowMs = 1000000;\n"
    "Date.now = () => nowMs;\n"
)

CALLS = (
    "startBusyStatus('送信中…', { button: 'send', buttonLabel: '送信中…' });\n"
    "if (els.send.textContent !== '送信中… 0秒') { console.error('t0: ' + els.send.textContent); process.exit(1); }\n"
    "if (els.status.textContent.indexOf('送信中…（0秒経過）') !== 0) { console.error('s0: ' + els.status.textContent); process.exit(1); }\n"
    "for (let i = 0; i < 3; i++) { nowMs += 1000; const run = pending.splice(0); run.forEach((p) => p.fn()); }\n"
    "if (els.send.textContent !== '送信中… 3秒') { console.error('t3: ' + els.send.textContent); process.exit(1); }\n"
    "setStatus('送信しました');\n"
    "if (pending.length !== 0) { console.error('timer not stopped'); process.exit(1); }\n"
    "for (let i = 0; i < 3; i++) { nowMs += 1000; const run = pending.splice(0); run.forEach((p) => p.fn()); }\n"
    "if (els.status.textContent !== '送信しました') { console.error('btn: ' + els.send.textContent + ' / ' + els.status.textContent); process.exit(1); }\n"
    "if (busyStatusNote(60).indexOf('上流が混み合っています') < 0) { console.error('note'); process.exit(1); }\n"
    "console.log('busy OK');\n"
)


@unittest.skipUnless(shutil.which("node"), "node is required")
class BusyStatusTest(unittest.TestCase):
    def test_elapsed_progression_and_stop(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = STUBS + block + "\n" + CALLS
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("busy OK", result.stdout)


class BusyStatusWiringTest(unittest.TestCase):
    def test_send_and_answer_use_it(self):
        # 送信（586回）と回答（108回）は上流遅延で最大200秒待つ実測があるため、
        # 経過秒を出して固まって見えないようにする。
        self.assertIn('startBusyStatus("送信中…", { button: "send", buttonLabel: "送信中…" });', SOURCE)
        self.assertIn('startBusyStatus("回答中…");', SOURCE)
        # 送信の後始末でタイマーを止める。
        idx = SOURCE.index("  } finally {\n    state.sending = false;")
        self.assertIn("stopBusyStatus();", SOURCE[idx:idx + 200])
        # setStatus が来たら止まる（役目終了）。
        self.assertIn("function setStatus(text) {\n  // 明示的なステータスが来たら経過秒表示は役目を終える。\n  stopBusyStatus();", SOURCE)


if __name__ == "__main__":
    unittest.main()
