import importlib.machinery
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_secreq", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_secreq", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


class SecretReqBadgePacingTest(unittest.TestCase):
    """承認待ちバッジの取得頻度を緩め、上流参照を減らす。

    30秒周期 × 全backend（18接続先）の取得が全リクエストの6割
    （9時間で22512件・2026-12-17実測）で、サーバーのTTLも30秒のため
    ほぼ毎回上流を見ていた。"""

    def test_client_interval_is_60s(self):
        self.assertIn(
            "setInterval(() => { if (!document.hidden) refreshSecretRequestBadge(); }, 60000);",
            SOURCE)

    def test_server_ttl_matches_interval(self):
        self.assertEqual(baton.SECRET_REQ_CACHE_TTL, 60)


if __name__ == "__main__":
    unittest.main()
