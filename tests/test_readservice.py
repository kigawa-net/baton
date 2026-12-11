"""read_service: OPENCODE_URL だけのときは URL のみ上書きし、パスワードは service.json から読む。"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_rs", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_rs", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

ENV_KEYS = ("OPENCODE_URL", "OPENCODE_PASSWORD", "OPENCODE_SERVER_PASSWORD", "OPENCODE_USERNAME")


class ReadServiceTest(unittest.TestCase):
    def run_case(self, env, info):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "service.json"
            if info is not None:
                f.write_text(json.dumps(info), encoding="utf-8")
            clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
            clean.update(env)
            with mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch.object(baton, "SERVICE_FILE", f):
                return baton.read_service()

    INFO = {"url": "http://0.0.0.0:8080", "password": "pw-file"}

    def test_service_file_only(self):
        self.assertEqual(self.run_case({}, self.INFO),
                         ("http://0.0.0.0:8080", "opencode", "pw-file"))

    def test_url_only_overrides_url_keeps_file_password(self):
        got = self.run_case({"OPENCODE_URL": "http://h:30080/"}, self.INFO)
        self.assertEqual(got, ("http://h:30080", "opencode", "pw-file"))

    def test_url_and_password_ignore_file(self):
        got = self.run_case({"OPENCODE_URL": "http://h:1", "OPENCODE_PASSWORD": "pw-env"}, None)
        self.assertEqual(got, ("http://h:1", "opencode", "pw-env"))

    def test_password_only_uses_file(self):
        got = self.run_case({"OPENCODE_PASSWORD": "pw-env"}, self.INFO)
        self.assertEqual(got, ("http://0.0.0.0:8080", "opencode", "pw-file"))

    def test_url_only_without_file_is_503(self):
        with self.assertRaises(baton.RelayError) as cm:
            self.run_case({"OPENCODE_URL": "http://h:1"}, None)
        self.assertEqual(cm.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
