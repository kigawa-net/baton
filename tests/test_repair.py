import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.original = baton.oc_request
        self.original_load_backends = baton.load_backends
        # fetch_all_projects はバックエンド設定があれば実サーバーへ問い合わせるため、
        # このクラスのテストは設定なし（oc_request へフォールバック）にして偽の応答を当てる。
        baton.load_backends = lambda: None

    def tearDown(self):
        baton.oc_request = self.original
        baton.load_backends = self.original_load_backends

    def handler(self):
        h = object.__new__(baton.Handler)
        h.server = SimpleNamespace(directory="/tmp")
        return h

    def fake(self, projects, sessions, active=None):
        def call(method, path, body=None, timeout=120.0):
            self.calls.append((method, path, body))
            if path.startswith("/api/session/active"):
                return {"data": active or {}}
            if path.startswith("/api/project"):
                return {"data": projects}
            if path.startswith("/api/session?"):
                return {"data": sessions, "cursor": {}}
            if path.endswith("/move"):
                return {"data": {}}
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = call

    def test_dry_run_matches_dir(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            projects = [{"id": "prj_1", "canonical": d1}]
            sessions = [
                {"id": "ses_ok0001", "projectID": "prj_1",
                 "location": {"directory": d1}},
                {"id": "ses_bad0001", "projectID": "prj_gone",
                 "location": {"directory": d1}},
                {"id": "ses_new0001", "projectID": "prj_gone",
                 "location": {"directory": d2}},
                {"id": "ses_nodir01", "projectID": "prj_gone",
                 "location": {"directory": ""}},
            ]
            self.fake(projects, sessions)
            res = self.handler().repair_orphan_sessions({"dryRun": True})
            self.assertTrue(res["dryRun"])
            ids = sorted(r["id"] for r in res["repaired"])
            self.assertEqual(ids, ["ses_bad0001", "ses_new0001"])
            self.assertEqual([u["id"] for u in res["unrepairable"]], ["ses_nodir01"])
            # dryRun では move しない
            self.assertFalse([c for c in self.calls if c[0] == "POST"])

    def test_real_move_calls_api(self):
        with tempfile.TemporaryDirectory() as d1:
            projects = [{"id": "prj_1", "canonical": d1}]
            sessions = [{"id": "ses_bad0001", "projectID": "prj_gone",
                         "location": {"directory": d1}}]
            self.fake(projects, sessions)
            res = self.handler().repair_orphan_sessions({})
            self.assertEqual(res["count"], 1)
            posts = [c for c in self.calls if c[0] == "POST"]
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0][1], "/api/session/ses_bad0001/move")
            self.assertEqual(posts[0][2], {"directory": d1})

    def test_missing_dir_is_candidate_move_decides(self):
        # baton から見えない directory でも pod 等リモートでは正当なため、
        # dryRun は候補として返し、成否は OpenCode の move 応答で判定する。
        projects = [{"id": "prj_1", "canonical": "/tmp/exists"}]
        sessions = [{"id": "ses_bad0001", "projectID": "prj_gone",
                     "location": {"directory": "/tmp/definitely-missing-xyz"}}]
        self.fake(projects, sessions)
        res = self.handler().repair_orphan_sessions({"dryRun": True})
        self.assertEqual([r["id"] for r in res["repaired"]], ["ses_bad0001"])
        self.assertEqual(res["unrepairable"], [])

    def test_failed_move_is_unrepairable(self):
        def call(method, path, body=None, timeout=120.0):
            self.calls.append((method, path, body))
            if path.startswith("/api/session/active"):
                return {"data": {}}
            if path.startswith("/api/project"):
                return {"data": [{"id": "prj_1", "canonical": "/tmp/exists"}]}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_bad0001", "projectID": "prj_gone",
                                  "location": {"directory": "/tmp/gone"}}],
                        "cursor": {}}
            if path.endswith("/move"):
                raise baton.RelayError("no such directory", 400)
            raise AssertionError(f"unexpected: {method} {path}")
        baton.oc_request = call
        res = self.handler().repair_orphan_sessions({})
        self.assertEqual(res["repaired"], [])
        self.assertEqual(len(res["unrepairable"]), 1)
        self.assertIn("no such directory", res["unrepairable"][0]["reason"])

    def test_active_session_is_skipped(self):
        with tempfile.TemporaryDirectory() as d1:
            projects = [{"id": "prj_1", "canonical": d1}]
            sessions = [{"id": "ses_bad0001", "projectID": "prj_gone",
                         "location": {"directory": d1}}]
            self.fake(projects, sessions, active={"ses_bad0001": True})
            res = self.handler().repair_orphan_sessions({})
            self.assertEqual(res["repaired"], [])
            self.assertEqual([s["id"] for s in res["skipped"]], ["ses_bad0001"])
            # move しない
            self.assertFalse([c for c in self.calls if c[0] == "POST"])

    def test_fetch_all_projects_merges_backends(self):
        orig_load, orig_req = baton.load_backends, baton._oc_request_to
        orig_conn = baton.backend_conn
        try:
            baton.load_backends = lambda: {
                "default": "b1",
                "order": ["b1", "b2"],
                "backends": {"b1": {"name": "b1"}, "b2": {"name": "b2"}},
            }
            seen = []

            def fake_req(conn, method, path, body=None, timeout=20.0):
                seen.append(path)
                if conn[0] == "http://b1":
                    return {"data": [{"id": "p1", "canonical": "/a"}]}
                return {"data": [{"id": "p1", "canonical": "/a"},
                                 {"id": "p2", "canonical": "/b"}]}

            baton.backend_conn = lambda b: ("http://" + b["name"], "u", "p")
            baton._oc_request_to = fake_req
            out = baton.fetch_all_projects()
            self.assertEqual(sorted(p["id"] for p in out), ["p1", "p2"])
        finally:
            baton.load_backends = orig_load
            baton._oc_request_to = orig_req
            baton.backend_conn = orig_conn

    def test_js_grouping(self):
        src = (ROOT / "baton").read_text(encoding="utf-8")
        self.assertIn("function normDir(", src)
        self.assertIn('return "d:" + dir;', src)
        self.assertIn("orphan-bar", src)
        self.assertIn("repairOrphans", src)
        self.assertIn('"/sessions/repair"', src)


if __name__ == "__main__":
    unittest.main()
