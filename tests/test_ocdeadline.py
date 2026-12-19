import importlib.machinery
import importlib.util
import os
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("baton_ocdeadline", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_ocdeadline", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


class OcTotalDeadlineTest(unittest.TestCase):
    def test_slow_upstream_is_cut_at_total_deadline(self):
        # urlopen の timeout は「無通信時間」なので、応答を続ける上流では
        # 合計を切れない（timeout=20 の頁送りが 131 秒滞留した実測）。
        # 合計時間で打ち切り、RelayError（503・再試行可）にする。
        real_open = baton.urllib.request.urlopen

        def slow(request, timeout=None):
            time.sleep(3)
            return None  # この行には到達しない

        env = {"OPENCODE_URL": "http://127.0.0.1:9", "OPENCODE_PASSWORD": "x"}
        with mock.patch.dict(os.environ, env):
            baton.urllib.request.urlopen = slow
            try:
                started = time.monotonic()
                with self.assertRaises(baton.RelayError) as caught:
                    baton._oc_request_to(None, "GET", "/api/session", timeout=1)
                took = time.monotonic() - started
            finally:
                baton.urllib.request.urlopen = real_open
        self.assertLess(took, 2.5, "合計時間の締切が効いていない")
        self.assertIn("応答がありません", str(caught.exception))
        self.assertEqual(caught.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
