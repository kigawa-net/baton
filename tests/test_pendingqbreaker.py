import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class PendingQBreakerTest(unittest.TestCase):
    def test_break_on_slow_upstream(self):
        # 上流が遅いとき（ストリーミング中など tail が45秒級になる）は
        # 10件の直列チェックを打ち切る。1回の実行が数分になるのを防ぐ。
        idx = SOURCE.index("async function refreshPendingQ()")
        block = SOURCE[idx:idx + 1400]
        self.assertIn("const t0 = Date.now();", block)
        self.assertIn("if (Date.now() - t0 > 5000) break;", block)


if __name__ == "__main__":
    unittest.main()
