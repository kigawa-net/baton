"""peek は、停止中の backend(503)でも、保存済みが無ければ空のプレビューを 200 で返す。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_peek", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_peek", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SID = "ses_d879339b3ffeFqXfgC5euyv3W4"


class PeekUnavailableTest(unittest.TestCase):
    def test_503_without_cache_returns_empty(self):
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
             mock.patch.object(baton, "oc_request", side_effect=baton.RelayError("接続できません", 503)):
            r = baton.session_peek(SID)
        self.assertEqual(r["text"], "")
        self.assertTrue(r["unavailable"])

    def test_404_still_raises(self):
        with mock.patch.object(baton, "message_cache_disk_get", return_value=None), \
             mock.patch.object(baton, "oc_request", side_effect=baton.RelayError("no", 404)):
            with self.assertRaises(baton.RelayError):
                baton.session_peek(SID)

    def test_cache_used_when_present(self):
        entry = {"messages": [{"type": "user", "time": {"created": 5}, "parts": []}]}
        with mock.patch.object(baton, "message_cache_disk_get", return_value=entry), \
             mock.patch.object(baton, "oc_request", side_effect=baton.RelayError("x", 503)):
            r = baton.session_peek(SID)
        self.assertEqual(r["at"], 5)


if __name__ == "__main__":
    unittest.main()
