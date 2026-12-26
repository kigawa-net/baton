"""pod 再起動後の初回 /api/provider が遅いので、戻った接続先を一度だけ温める。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_warm", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_warm", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {"default": "a", "backends": [
    {"name": "a", "url": "http://a:1", "password": "pw"},
    {"name": "b", "url": "http://b:1", "password": "pw"}]}


class WarmTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        f = pathlib.Path(self.d.name) / "backends.json"
        f.write_text(json.dumps(CFG), encoding="utf-8")
        p = mock.patch.object(baton, "BACKENDS_FILE", f)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.d.cleanup)
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton._BACKEND_UP.clear()
        self.up = {"http://a:1": True, "http://b:1": False}
        self.warmed = []
        self.done = threading.Event()

        def fake(conn, method, path, body=None, timeout=1):
            url = conn[0]
            if path == "/api/credential":
                if not self.up[url]:
                    raise baton.RelayError("down", 503)
                return {"data": []}
            if path == "/api/provider":
                self.warmed.append(url)
                self.done.set()
                return {"data": []}
            raise AssertionError(path)
        p2 = mock.patch.object(baton, "_oc_request_to", fake)
        p2.start()
        self.addCleanup(p2.stop)

    def test_warms_once_when_backend_comes_back(self):
        self.assertEqual(baton.warm_backends(), ["a"])      # 初回: 応答する a だけ温める
        self.done.wait(2)
        self.assertEqual(baton.warm_backends(), [])         # 連続して up なら再度は温めない
        self.up["http://b:1"] = True
        self.assertEqual(baton.warm_backends(), ["b"])      # down→up で温める
        self.up["http://a:1"] = False
        baton.warm_backends()
        self.up["http://a:1"] = True
        self.assertEqual(baton.warm_backends(), ["a"])      # 再起動(落ちて戻る)でもう一度

    def test_asleep_backend_is_not_probed_and_observation_clears_memory(self):
        # 停止中の backend には繋がない (endpoint が無いので、繋いでも timeout
        # まで待つだけで IPVS が no destination available の kernel log を出す)。
        # 休止の記憶は replicas の観測 (coldstart_observe_replicas) で直し、
        # 戻ったことが分かったあとの周期で温め直す。
        baton.coldstart_note("a", 0)
        self.addCleanup(baton.COLDSTART["replicas"].pop, "a", None)
        self.addCleanup(baton.COLDSTART["replicas"].pop, "b", None)
        self.assertTrue(baton.coldstart_asleep("a"))
        self.assertEqual(baton.warm_backends(), [])          # a には繋がらない
        self.assertTrue(baton.coldstart_asleep("a"))
        # 観測で replicas=1 が分かれば、up と判定して温める (休止の記憶も直る)。
        baton.coldstart_note("a", 1)
        self.assertEqual(baton.warm_backends(), ["a"])
        self.assertFalse(baton.coldstart_asleep("a"))


if __name__ == "__main__":
    unittest.main()
