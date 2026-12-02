import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ListModelsTest(unittest.TestCase):
    def test_mapping_and_skip_invalid(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": [
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p1", "id": "", "name": "bad"},
            {"nope": True},
            {"providerID": "p2", "id": "m2"},
        ]}
        try:
            out = baton.list_models()
        finally:
            baton.oc_request = orig
        self.assertEqual(out["models"], [
            {"providerID": "p1", "id": "m1", "name": "M1"},
            {"providerID": "p2", "id": "m2", "name": "m2"}
        ])


class SessionModelTest(unittest.TestCase):
    def test_extract(self):
        orig = baton.oc_request
        baton.oc_request = lambda method, path, body=None, timeout=120: {"data": {
            "id": "ses_1", "agent": "build",
            "model": {"providerID": "p1", "id": "m1", "variant": "default"}}}
        try:
            out = baton.session_model("ses_1")
        finally:
            baton.oc_request = orig
        self.assertEqual(out["model"]["id"], "m1")
        self.assertEqual(out["agent"], "build")


class SwitchModelTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_switch_posts_ref(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {}}
        baton.oc_request = fake
        try:
            out = self.handler().switch_session_model(
                "ses_1", {"providerID": "p1", "id": "m1"})
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_1",
                              "model": {"providerID": "p1", "id": "m1"}})
        self.assertEqual(calls[0][1], "/api/session/ses_1/model")
        self.assertEqual(calls[0][2], {"model": {"providerID": "p1", "id": "m1"}})

    def test_switch_missing(self):
        with self.assertRaises(baton.RelayError):
            self.handler().switch_session_model("ses_1", {"providerID": "p1"})

    def test_switch_bad_session(self):
        with self.assertRaises(baton.RelayError):
            self.handler().switch_session_model("bad id", {"providerID": "p1", "id": "m1"})


class ForkTest(unittest.TestCase):
    def test_fork(self):
        orig = baton.oc_request
        calls = []

        def fake(method, path, body=None, timeout=120):
            calls.append((method, path, body))
            return {"data": {"id": "ses_2"}}
        baton.oc_request = fake
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            out = handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig
        self.assertEqual(out, {"sessionID": "ses_2"})
        self.assertEqual(calls[0][1], "/api/session/ses_1/fork")

    def test_fork_no_id(self):
        orig = baton.oc_request
        baton.oc_request = lambda *a, **k: {"data": {}}
        try:
            handler = object.__new__(baton.Handler)
            handler.server = SimpleNamespace(directory="/tmp")
            with self.assertRaises(baton.RelayError):
                handler.fork_session("ses_1", None)
        finally:
            baton.oc_request = orig


if __name__ == "__main__":
    unittest.main()
