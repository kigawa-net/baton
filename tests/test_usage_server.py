import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


USAGE_LOG_MAX_DEFAULT = baton.USAGE_LOG_MAX  # import 直後の値（各テストの setUp で上書きされる前）


class UsageServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_file = baton.USAGE_FILE
        self.orig_max = baton.USAGE_LOG_MAX
        baton.USAGE_FILE = Path(self.tmp.name) / "usage.json"
        baton.USAGE_LOG_MAX = 5

    def test_log_cap_is_20000(self):
        # 利用履歴は監査の0回判定用に約4週間分を残す（20000件・約25日）。
        # v0.10.354 で README だけ更新して本体の変更が漏れていたので、
        # 定数を明示的に固定する。setUp が上書きする前の値（import 直後）を見る。
        self.assertEqual(USAGE_LOG_MAX_DEFAULT, 20000)

    def tearDown(self):
        baton.USAGE_FILE = self.orig_file
        baton.USAGE_LOG_MAX = self.orig_max
        self.tmp.cleanup()

    def test_record_and_stats(self):
        t0 = 1796000000000
        baton.usage_record("ui:send", t0)
        baton.usage_record("ui:send", t0 + 1000)
        baton.usage_record("ui:stop", t0 + 2000)
        stats = baton.usage_stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["since"], t0)
        self.assertEqual(stats["byKey"], [("ui:send", 2), ("ui:stop", 1)])
        self.assertEqual([n for _, n in stats["byDay"]], [3])
        import re as _re
        self.assertTrue(_re.match(r"^\d{4}-\d{2}-\d{2}$", stats["byDay"][0][0]))
        self.assertEqual([e["k"] for e in stats["recent"]], ["ui:stop", "ui:send", "ui:send"])

    def test_empty_stats(self):
        stats = baton.usage_stats()
        self.assertEqual(stats, {"total": 0, "since": None, "byKey": [], "byDay": [], "recent": []})

    def test_bad_key_rejected(self):
        for bad in ["send", "", "ui:" + "x" * 49, "ui:has space", None, 123]:
            with self.assertRaises(baton.RelayError, msg=str(bad)):
                baton.usage_record(bad)

    def test_bad_time_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.usage_record("ui:send", -1)
        with self.assertRaises(baton.RelayError):
            baton.usage_record("ui:send", "not-a-number")

    def test_trim_to_max(self):
        for i in range(8):
            baton.usage_record("ui:send", 1796000000000 + i)
        stats = baton.usage_stats()
        self.assertEqual(stats["total"], 5)

    def test_batch(self):
        total = baton.usage_record_batch([
            {"t": 1796000000000, "k": "ui:send"},
            {"t": 1796000001000, "k": "ui:stop"},
            {"t": 1796000002000, "k": "bogus"},
            {"t": "bad", "k": "ui:send"},
            "not-a-dict",
        ])
        self.assertEqual(total, 2)
        stats = baton.usage_stats()
        self.assertEqual(stats["total"], 2)

    def test_batch_rejected(self):
        with self.assertRaises(baton.RelayError):
            baton.usage_record_batch("not-a-list")
        with self.assertRaises(baton.RelayError):
            baton.usage_record_batch([{"t": 1, "k": "ui:a"}] * (baton.USAGE_LOG_MAX + 1))

    def test_broken_file(self):
        baton.USAGE_FILE.write_text("{bad", encoding="utf-8")
        self.assertEqual(baton.usage_stats()["total"], 0)
        baton.USAGE_FILE.write_text('{"not": "a list"}', encoding="utf-8")
        self.assertEqual(baton.usage_stats()["total"], 0)


if __name__ == "__main__":
    unittest.main()
