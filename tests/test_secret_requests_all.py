"""GET /secret-requests?all=1: 全バックエンドの承認待ちを1回で返す。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("baton_secreq_all", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_secreq_all", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SecretRequestsAllTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.d.name) / "pods"
        backends_file = pathlib.Path(self.d.name) / "backends.json"
        backends_file.write_text(json.dumps({
            "default": "main",
            "backends": [
                {"name": "main", "url": "http://127.0.0.1:4096"},
                {"name": "a-pod", "url": "http://opencode-backend-a-pod"},
                {"name": "b-pod", "url": "http://opencode-backend-b-pod"},
            ],
        }), encoding="utf-8")
        self.patches = [
            mock.patch.object(baton, "POD_PASSWORD_BASE", base),
            mock.patch.object(baton, "BACKENDS_FILE", backends_file),
            # pod 側の読み取り（kubectl）はこのテストでは扱わない。
            mock.patch.object(baton, "secret_requests_from_pod", return_value=[]),
        ]
        for p in self.patches:
            p.start()
        baton._BACKENDS_CACHE.update(key=None, value=None)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def write_requests(self, short, names):
        path = baton.POD_PASSWORD_BASE / short / "secret-requests.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(
            [{"name": n, "reason": "", "requestedBy": "", "requestedAt": 1}
             for n in names], ensure_ascii=False), encoding="utf-8")

    def test_merges_all_backends_in_order_and_tags_backend(self):
        self.write_requests("main", ["M1"])
        self.write_requests("b-pod", ["B1", "B2"])
        out = baton.list_all_secret_requests()
        self.assertTrue(out["all"])
        self.assertEqual(out["backends"], ["main", "a-pod", "b-pod"])
        self.assertEqual(out["backend"], "main")
        self.assertEqual(
            [(r["name"], r["backend"]) for r in out["requests"]],
            [("M1", "main"), ("B1", "b-pod"), ("B2", "b-pod")])

    def test_one_backend_failure_does_not_break_the_rest(self):
        def fake_all(short):
            if short == "a-pod":
                raise baton.RelayError("boom")
            return [{"name": short}]
        with mock.patch.object(baton, "_all_secret_requests", side_effect=fake_all):
            out = baton.list_all_secret_requests()
        self.assertEqual([(r["name"], r["backend"]) for r in out["requests"]],
                         [("main", "main"), ("b-pod", "b-pod")])

    def test_empty_when_no_requests(self):
        out = baton.list_all_secret_requests()
        self.assertEqual(out["requests"], [])
        self.assertTrue(out["all"])

    def test_route_wires_all_flag(self):
        self.assertIn('query.get("all")', SOURCE)
        self.assertIn("list_all_secret_requests()", SOURCE)


if __name__ == "__main__":
    unittest.main()
