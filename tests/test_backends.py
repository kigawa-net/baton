"""複数バックエンド: directory / セッション ID / 一覧合成の振り分け。"""
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_be", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_be", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

CFG = {
    "default": "main",
    "backends": [
        {"name": "main"},
        {"name": "b", "url": "http://b:1", "password": "pw",
         "directories": ["/dev/proj-b"]},
        {"name": "c", "url": "http://c:1", "password": "pw",
         "directories": ["/dev/proj-b/sub"]},
    ],
}


class BackendsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = pathlib.Path(self.d.name) / "backends.json"
        self.f.write_text(json.dumps(CFG), encoding="utf-8")
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.SESSION_BACKEND.clear()
        self.calls = []
        self.owner = {}   # session id -> backend url
        self.lists = {}   # url -> list of pages
        self.creds = {}

        def fake(conn, method, path, body=None, timeout=1):
            url = conn[0] if conn else "http://main"
            self.calls.append((url, method, path))
            base, _, qs = path.partition("?")
            if base.startswith("/api/session/ses") and method == "GET" and base.count("/") == 3:
                if self.owner.get(base.rsplit("/", 1)[1]) != url:
                    raise baton.RelayError("nf", 404)
                return {"data": {}}
            if base == "/api/session" and method == "GET":
                pages = self.lists.get(url, [[]])
                cur = dict(x.split("=") for x in qs.split("&") if "=" in x).get("cursor")
                i = int(cur) if cur else 0
                out = {"data": pages[i]}
                if i + 1 < len(pages):
                    out["cursor"] = {"next": str(i + 1)}
                return out
            if base == "/api/credential" and method == "GET":
                return {"data": self.creds.setdefault(url, [])}
            if base == "/api/credential" and method == "POST":
                n = len(self.creds.setdefault(url, [])) + 1
                self.creds[url].append({"id": "c%s_%d" % (url[-2], n), "integrationID": body["integrationID"], "label": body["label"]})
                return {"data": self.creds[url][-1]}
            if base.startswith("/api/credential/"):
                return {"data": {"ok": True}}
            if base == "/api/session/active":
                return {"data": {("act-" + url): {}}}
            if base == "/api/session" and method == "POST":
                return {"data": {"id": "ses_new_" + url[-1]}}
            return {"data": url}

        self.accounts_file = pathlib.Path(self.d.name) / "accounts.json"
        self.patches = [
            mock.patch.object(baton, "BACKENDS_FILE", self.f),
            mock.patch.object(baton, "ACCOUNTS_FILE", self.accounts_file),
            mock.patch.object(baton, "_oc_request_to", side_effect=fake),
            mock.patch.object(baton, "read_service", return_value=("http://main", "u", "p")),
            mock.patch.object(baton, "load_config", return_value={}),
            # セッション専用 pod（既定有効）はこのファイルの対象外。環境変数で無効化する。
            mock.patch.dict(baton.os.environ, {"BATON_SESSION_PODS": "0"}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def test_no_file_is_legacy(self):
        self.f.unlink()
        baton._BACKENDS_CACHE.update(key=None, value=None)
        baton.oc_request("GET", "/api/info")
        self.assertEqual(self.calls, [("http://main", "GET", "/api/info")])

    def test_new_session_longest_prefix(self):
        # 割り当ての無いディレクトリは、main（url 無し・廃止予定）ではなく
        # 最初の pod へ寄せられる（v0.10.418。test_main_deprecation も参照）。
        for dire, want in (("/dev/proj-b/x", "http://b:1"), ("/dev/proj-b/sub/y", "http://c:1"),
                           ("/dev/other", "http://b:1"), ("", "http://b:1")):
            self.calls.clear()
            baton.oc_request("POST", "/api/session",
                             {"location": {"directory": dire}} if dire else {})
            self.assertEqual(self.calls[0][0], want)

    def test_session_routed_by_owner_and_cached(self):
        self.owner["ses_x"] = "http://c:1"
        r = baton.oc_request("POST", "/api/session/ses_x/prompt", {})
        self.assertEqual(r["data"], "http://c:1")
        self.calls.clear()
        baton.oc_request("POST", "/api/session/ses_x/interrupt", {})
        self.assertEqual(len(self.calls), 1)  # 2回目は問い合わせなし

    def test_unknown_session_falls_back_to_default(self):
        r = baton.oc_request("POST", "/api/session/ses_zzz/prompt", {})
        self.assertEqual(r["data"], "http://main")

    def test_password_file_plain_and_json(self):
        pf = pathlib.Path(self.d.name) / "pw.txt"
        pf.write_text("secret\n", encoding="utf-8")
        self.assertEqual(baton.backend_conn({"name": "x", "url": "http://x", "password_file": str(pf)})[2], "secret")
        pf.write_text(json.dumps({"password": "j"}), encoding="utf-8")
        self.assertEqual(baton.backend_conn({"name": "x", "url": "http://x", "password_file": str(pf)})[2], "j")

    def test_credential_add_fans_out_to_all(self):
        baton.oc_request("POST", "/api/credential", {"integrationID": "opencode", "label": "Personal", "value": {}})
        posts = [c for c in self.calls if c[1] == "POST" and c[2] == "/api/credential"]
        self.assertEqual({c[0] for c in posts}, {"http://main", "http://b:1", "http://c:1"})

    def test_credential_readd_replaces_same_label(self):
        self.creds["http://main"] = [{"id": "old-m", "integrationID": "opencode", "label": "Personal"},
                                     {"id": "keep-m", "integrationID": "opencode", "label": "Other"}]
        self.creds["http://b:1"] = [{"id": "old-b", "integrationID": "opencode", "label": "Personal"}]
        self.creds["http://c:1"] = []  # c には、まだ無い
        baton.oc_request("POST", "/api/credential", {"integrationID": "opencode", "label": "Personal", "value": {}})
        dels = {c[2] for c in self.calls if c[1] == "DELETE"}
        self.assertEqual(dels, {"/api/credential/old-m", "/api/credential/old-b"})

    def test_sync_adds_missing_key_credentials_only(self):
        k = {"type": "key", "key": "K"}
        self.creds["http://main"] = [
            {"id": "m1", "integrationID": "opencode", "label": "Personal", "active": True, "value": k},
            {"id": "m2", "integrationID": "recl", "label": "oauth", "active": True, "value": {"type": "oauth"}},
            {"id": "m3", "integrationID": "x", "label": "has", "active": False, "value": k},
        ]
        self.creds["http://b:1"] = [{"id": "b1", "integrationID": "x", "label": "has", "active": False}]
        self.creds["http://c:1"] = [{"id": "c1", "integrationID": "opencode", "label": "Other", "active": True}]
        n = baton.sync_credentials()
        posts = [(c[0], c[2]) for c in self.calls if c[1] == "POST" and c[2] == "/api/credential"]
        # b: Personal の 1 件、c: Personal と has の 2 件。OAuth(recl)は複製しない。
        self.assertEqual(n, 3)
        self.assertEqual(sorted(u for u, _ in posts), ["http://b:1", "http://c:1", "http://c:1"])
        # default の API キーが baton 側の正本に取り込まれている
        stored = baton._accounts_store_load()
        self.assertEqual({(c["integrationID"], c["label"], c["active"]) for c in stored},
                         {("opencode", "Personal", True), ("x", "has", False)})
        # 2 回目は、追加済みなので何もしない
        self.assertEqual(baton.sync_credentials(), 0)

    def test_credential_activate_and_delete_follow_by_label(self):
        for url in ("http://main", "http://b:1", "http://c:1"):
            self.creds[url] = [{"id": "id-" + url.split("//")[1].replace(":", "_"), "integrationID": "opencode", "label": "Personal"}]
        self.calls.clear()
        baton.oc_request("POST", "/api/credential/id-main/activate")
        acts = [c for c in self.calls if c[1] == "POST" and c[2].endswith("/activate")]
        self.assertEqual({c[2] for c in acts},
                         {"/api/credential/id-main/activate", "/api/credential/id-b_1/activate",
                          "/api/credential/id-c_1/activate"})
        self.calls.clear()
        baton.oc_request("DELETE", "/api/credential/id-main")
        dels = [c for c in self.calls if c[1] == "DELETE"]
        self.assertEqual(len(dels), 3)

    def test_other_paths_go_default(self):
        self.assertEqual(baton.oc_request("GET", "/api/config")["data"], "http://main")

    def test_list_merged_sorted_with_cursors(self):
        mk = lambda i, t: {"id": i, "time": {"updated": t}}
        self.lists = {"http://main": [[mk("ses_a", 10)], [mk("ses_a2", 5)]],
                      "http://b:1": [[mk("ses_b", 30)]], "http://c:1": [[]]}
        d = baton.oc_request("GET", "/api/session?limit=50&order=desc")
        self.assertEqual([x["id"] for x in d["data"]], ["ses_b", "ses_a"])
        nxt = d["cursor"]["next"]
        self.assertEqual(json.loads(nxt), {"main": "1"})
        d2 = baton.oc_request("GET", "/api/session?limit=50&cursor=" + urllib_quote(nxt))
        self.assertEqual([x["id"] for x in d2["data"]], ["ses_a2"])
        self.assertNotIn("cursor", d2)
        self.assertEqual(baton.SESSION_BACKEND["ses_b"], "b")
        # ターミナルを同じ pod で開くため、各セッションに backend 名を付ける。
        by_id = {x["id"]: x.get("backend") for x in d["data"]}
        self.assertEqual(by_id, {"ses_b": "b", "ses_a": "main"})

    def test_active_merged(self):
        d = baton.oc_request("GET", "/api/session/active")
        self.assertEqual(set(d["data"]), {"act-http://main", "act-http://b:1", "act-http://c:1"})

    def test_one_backend_down_still_lists(self):
        orig = baton._oc_request_to.side_effect

        def flaky(conn, *a, **k):
            if conn and conn[0] == "http://b:1":
                raise baton.RelayError("down", 503)
            return orig(conn, *a, **k)
        baton._oc_request_to.side_effect = flaky
        d = baton.oc_request("GET", "/api/session")
        self.assertEqual(d["data"], [])


def urllib_quote(s):
    import urllib.parse
    return urllib.parse.quote(s, safe="")



class BackendsStatusTest(unittest.TestCase):
    def test_single_connection_without_file(self):
        with mock.patch.object(baton, "load_backends", return_value=None), \
                mock.patch.object(baton, "read_service", return_value=("http://x", "u", "p")), \
                mock.patch.object(baton, "_oc_request_to", return_value={"version": "2.3.0", "hostname": "h"}):
            out = baton.backends_status()
        self.assertEqual(len(out["backends"]), 1)
        self.assertTrue(out["backends"][0]["ok"])
        self.assertTrue(out["backends"][0]["default"])

    def test_probes_run_in_parallel(self):
        # 直列だと「5秒 × 接続先の数」で 10-30 秒になるため、確認は並列。
        cfg = {"default": "a", "order": ["a", "b", "c"],
               "backends": {n: {"name": n, "url": f"http://{n}"} for n in "abc"}}
        state = {"now": 0, "max": 0}
        lock = threading.Lock()

        def fake(conn, *args, **kwargs):
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.15)
            with lock:
                state["now"] -= 1
            return {"version": "1"}

        with mock.patch.object(baton, "load_backends", return_value=cfg), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            out = baton.backends_status()
        self.assertEqual(len(out["backends"]), 3)
        self.assertTrue(all(item["ok"] for item in out["backends"]))
        self.assertGreater(state["max"], 1)  # 同時に複数を確認している

    def test_probes_scale_with_many_backends(self):
        # worker が 8 固定だと 30 件で 4 回並列に分かれ、5秒×4回待たされる。
        names = [f"b{i}" for i in range(12)]
        cfg = {"default": "b0", "order": names,
               "backends": {n: {"name": n, "url": f"http://{n}"} for n in names}}
        state = {"now": 0, "max": 0}
        lock = threading.Lock()

        def fake(conn, *args, **kwargs):
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.15)
            with lock:
                state["now"] -= 1
            return {"version": "1"}

        with mock.patch.object(baton, "load_backends", return_value=cfg), \
                mock.patch.object(baton, "coldstart_targets", return_value={}), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            out = baton.backends_status()
        self.assertEqual(len(out["backends"]), 12)
        self.assertGreater(state["max"], 8)

    def test_asleep_and_waking_backends_are_not_probed(self):
        cfg = {"default": "a", "order": ["a", "b", "c"],
               "backends": {n: {"name": n, "url": f"http://{n}"} for n in "abc"}}
        calls = []

        def fake(conn, *args, **kwargs):
            calls.append(conn[0])
            return {"version": "1"}

        def asleep(name):
            return name == "b"

        def waking(name):
            return name == "c"

        with mock.patch.object(baton, "load_backends", return_value=cfg), \
                mock.patch.object(baton, "coldstart_targets", return_value={}), \
                mock.patch.object(baton, "coldstart_asleep", side_effect=asleep), \
                mock.patch.object(baton, "coldstart_waking", side_effect=waking), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            out = baton.backends_status()["backends"]
        self.assertEqual(calls, ["http://a"])
        self.assertTrue(out[0]["ok"])
        self.assertFalse(out[1]["ok"])
        self.assertTrue(out[1]["asleep"])
        self.assertFalse(out[2]["ok"])
        self.assertTrue(out[2]["waking"])

    def test_down_backend_reports_error(self):
        cfg = {"default": "a", "order": ["a", "b"],
               "backends": {"a": {"name": "a", "url": "http://a"}, "b": {"name": "b", "url": "http://b", "directories": ["/d"]}}}

        def fake(conn, *a, **k):
            if conn[0] == "http://b":
                raise baton.RelayError("down", 503)
            return {"version": "1"}
        with mock.patch.object(baton, "load_backends", return_value=cfg), \
                mock.patch.object(baton, "_oc_request_to", side_effect=fake):
            out = baton.backends_status()["backends"]
        self.assertTrue(out[0]["ok"])
        self.assertFalse(out[1]["ok"])
        self.assertEqual(out[1]["directories"], ["/d"])


if __name__ == "__main__":
    unittest.main()
