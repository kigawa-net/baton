import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_msgcachecap_mod", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_msgcachecap_mod", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class MessageCacheCapTest(unittest.TestCase):
    def setUp(self):
        baton.MESSAGE_CACHE.clear()
        baton._MESSAGES_PACK.clear()

    def tearDown(self):
        baton.MESSAGE_CACHE.clear()
        baton._MESSAGES_PACK.clear()

    def test_cache_keeps_as_many_sessions_as_client(self):
        # 2分間に39回セッションを切り替える見比べがあるため、クライアントの
        # 会話キャッシュ（12件）と同じ数までサーバー側も残す。
        for i in range(12):
            baton.message_cache_put(f"ses_{i}", [{"id": f"m{i}"}])
        self.assertEqual(len(baton.MESSAGE_CACHE), 12)
        self.assertGreaterEqual(baton.MESSAGE_CACHE_MAX, 12)
        self.assertGreaterEqual(baton.MESSAGES_PACK_MAX, 12)

    def test_oldest_evicted_after_capacity(self):
        for i in range(12):
            baton.message_cache_put(f"ses_{i}", [{"id": f"m{i}"}])
        baton.MESSAGE_CACHE["ses_0"]["at"] = 1
        baton.message_cache_put("ses_12", [{"id": "m12"}])
        self.assertNotIn("ses_0", baton.MESSAGE_CACHE)
        self.assertIn("ses_12", baton.MESSAGE_CACHE)
        self.assertEqual(len(baton.MESSAGE_CACHE), 12)


if __name__ == "__main__":
    unittest.main()
