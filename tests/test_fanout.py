import importlib.machinery
import importlib.util
import pathlib
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("baton_fanout", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_fanout", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)

NAMES = ["main", "a", "b", "c"]


def cfg():
    return {"order": NAMES, "default": "main",
            "backends": {n: {"url": f"http://x/{n}"} for n in NAMES}}


class FanoutTest(unittest.TestCase):
    def patch(self, asleep=(), targets=("a", "b", "c"), request=None):
        stack = [
            mock.patch.object(baton, "coldstart_asleep", lambda n: n in asleep),
            mock.patch.object(baton, "coldstart_is_target", lambda n: n in targets),
            mock.patch.object(baton, "backend_conn", lambda b: b["url"]),
            mock.patch.object(baton, "_oc_request_to", request),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)

    def test_asleep_backend_is_not_called(self):
        called = []

        def req(conn, method, path, body, timeout):
            called.append(conn)
            return {"data": []}

        self.patch(asleep=("a", "b"), request=req)
        res = baton._fanout_get(cfg(), [(n, "/api/project") for n in NAMES], 20)
        self.assertEqual(sorted(called), ["http://x/c", "http://x/main"])
        self.assertEqual(res["a"][1].status, 503)
        self.assertIsNone(res["main"][1])

    def test_slow_backends_run_in_parallel(self):
        def req(conn, method, path, body, timeout):
            time.sleep(0.3)
            return {"data": []}

        self.patch(request=req)
        t0 = time.monotonic()
        baton._fanout_get(cfg(), [(n, "/x") for n in NAMES], 20)
        self.assertLess(time.monotonic() - t0, 0.9)  # 直列なら 1.2 秒

    def test_cold_targets_get_short_timeout(self):
        seen = {}

        def req(conn, method, path, body, timeout):
            seen[conn] = timeout
            return {"data": []}

        self.patch(request=req)
        baton._fanout_get(cfg(), [(n, "/x") for n in NAMES], 20)
        self.assertEqual(seen["http://x/main"], 20)
        self.assertEqual(seen["http://x/a"], baton.FANOUT_COLD_TIMEOUT)

    def test_error_is_returned_not_raised(self):
        def req(conn, method, path, body, timeout):
            raise baton.RelayError("down", 503)

        self.patch(request=req)
        res = baton._fanout_get(cfg(), [("a", "/x")], 20)
        self.assertEqual(res["a"][1].status, 503)

    def test_projects_use_cache_for_asleep(self):
        def req(conn, method, path, body, timeout):
            return {"data": [{"id": "p-" + conn[-1]}]}

        self.patch(asleep=("a",), request=req)
        with mock.patch.object(baton, "load_backends", cfg), \
                mock.patch.object(baton, "session_cache_projects",
                                  lambda n: [{"id": "cached-" + n}]), \
                mock.patch.object(baton, "session_cache_put_projects", lambda n, i: None):
            out = baton.fetch_all_projects(timeout=20)
        ids = [p["id"] for p in out]
        self.assertEqual(ids, ["p-n", "cached-a", "p-b", "p-c"])


if __name__ == "__main__":
    unittest.main()
