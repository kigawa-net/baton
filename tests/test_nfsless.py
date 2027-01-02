"""pod から NFS を外す（config/state/share は seed、dev は workspace PVC）。"""
import importlib.machinery
import importlib.util
import io
import json
import pathlib
import stat
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton_nfsless", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_nfsless", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

DEPLOY_FIXTURE = {
    "apiVersion": "apps/v1", "kind": "Deployment",
    "metadata": {"name": "opencode-backend-baton",
                 "namespace": "kigawa-net-opencode"},
    "spec": {"replicas": 1,
             "selector": {"matchLabels": {"app": "opencode-backend-baton"}},
             "template": {"metadata": {"labels": {"app": "opencode-backend-baton"}},
                          "spec": {
                              "containers": [{
                                  "name": "opencode", "image": "img:1",
                                  "command": ["sh", "-c",
                                              "cp /nfs/share/auth.json /data/x; "
                                              "exec entrypoint.sh"],
                                  "env": [
                                      {"name": "XDG_STATE_HOME",
                                       "value": "/nfs/state/pods/baton"},
                                      {"name": "OPENCODE_PASSWORD_FILE",
                                       "value": "/nfs/state/pods/baton/opencode/pod.password"},
                                      {"name": "HF_HOME", "value": "/scratch/huggingface"},
                                  ],
                                  "volumeMounts": [
                                      {"name": "data", "mountPath": "/data/opencode"},
                                      {"name": "share-opencode",
                                       "mountPath": "/nfs/share", "readOnly": True},
                                      {"name": "state-opencode",
                                       "mountPath": "/nfs/state"},
                                      {"name": "config-opencode",
                                       "mountPath": "/home/kigawa/.config/opencode"},
                                      {"name": "config-gh",
                                       "mountPath": "/home/kigawa/.config/gh"},
                                      {"name": "dev", "mountPath": "/home/kigawa/dev"},
                                      {"name": "scratch", "mountPath": "/scratch"},
                                  ]}],
                              "volumes": [
                                  {"name": "data", "persistentVolumeClaim":
                                   {"claimName": "opencode-backend-baton-data"}},
                                  {"name": "share-opencode", "nfs": {
                                      "server": "192.168.1.242",
                                      "path": "/home/kigawa/.local/share/opencode"}},
                                  {"name": "state-opencode", "nfs": {
                                      "server": "192.168.1.242",
                                      "path": "/home/kigawa/.local/state/opencode"}},
                                  {"name": "config-opencode", "nfs": {
                                      "server": "192.168.1.242",
                                      "path": "/home/kigawa/.config/opencode"}},
                                  {"name": "config-gh", "persistentVolumeClaim":
                                   {"claimName": baton.GH_PVC_NAME}},
                                  {"name": "dev", "nfs": {
                                      "server": "192.168.1.242",
                                      "path": "/home/kigawa/dev"}},
                                  {"name": "scratch", "emptyDir": {}},
                              ]}}}}


class EnsureNfsFreeTest(unittest.TestCase):
    def test_strips_nfs_and_adds_rbd(self):
        out = baton.ensure_nfs_free(json.loads(json.dumps(DEPLOY_FIXTURE)), "docs")
        podspec = out["spec"]["template"]["spec"]
        text = json.dumps(podspec)
        self.assertNotIn('"nfs"', text)
        self.assertNotIn("/nfs/", text)
        volumes = {v["name"]: v for v in podspec["volumes"]}
        self.assertIn("data", volumes)
        self.assertEqual(volumes["workspace"]["persistentVolumeClaim"],
                         {"claimName": "opencode-backend-docs-workspace"})
        self.assertEqual(volumes["config-gh"]["persistentVolumeClaim"],
                         {"claimName": baton.GH_PVC_NAME})
        self.assertIn("scratch", volumes)
        container = podspec["containers"][0]
        mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
        self.assertEqual(mounts["workspace"], "/home/kigawa/dev")
        self.assertEqual(mounts["data"], "/data/opencode")
        self.assertEqual(mounts["config-gh"], "/home/kigawa/.config/gh")
        self.assertNotIn("dev", mounts)
        env = {e["name"]: e["value"] for e in container["env"]}
        self.assertEqual(env["XDG_STATE_HOME"],
                         "/data/opencode/state/pods/docs")
        self.assertEqual(env["OPENCODE_PASSWORD_FILE"],
                         "/data/opencode/state/pods/docs/opencode/pod.password")
        self.assertEqual(env["HF_HOME"], "/scratch/huggingface")
        # 起動コマンドは NFS 参照をやめ、config/state を symlink する。
        command = " ".join(container["command"])
        self.assertNotIn("/nfs/", command)
        self.assertIn("ln -s /data/opencode/config", command)
        self.assertIn("entrypoint.sh", command)

    def test_idempotent(self):
        once = baton.ensure_nfs_free(json.loads(json.dumps(DEPLOY_FIXTURE)), "docs")
        twice = baton.ensure_nfs_free(json.loads(json.dumps(once)), "docs")
        podspec = twice["spec"]["template"]["spec"]
        names = [v["name"] for v in podspec["volumes"]]
        self.assertEqual(len(names), len(set(names)))
        mounts = [m["name"] for m in podspec["containers"][0]["volumeMounts"]]
        self.assertEqual(len(mounts), len(set(mounts)))

    def test_missing_spec_is_500(self):
        with self.assertRaises(baton.RelayError) as ctx:
            baton.ensure_nfs_free({"spec": {}}, "docs")
        self.assertEqual(ctx.exception.status, 500)


class SeedFilesTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.home = pathlib.Path(self.d.name)
        self.patches = [
            mock.patch.object(baton, "HOME", self.home),
            mock.patch.object(baton, "POD_PASSWORD_BASE",
                              self.home / ".local/state/opencode/pods"),
            # pod 内では XDG_DATA_HOME=/data/opencode。テストでは一時ディレクトリに向ける。
            mock.patch.dict("os.environ",
                            {"XDG_DATA_HOME": str(self.home / "data")}),
            mock.patch.object(baton, "db_enabled", return_value=False),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def _write(self, rel, data=b"x"):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_config_tree_excludes_heavy_dirs(self):
        self._write(".config/opencode/opencode.json", b"{}")
        self._write(".config/opencode/skills/a.md", b"skill")
        # 小さいスクリプトは seed する（shellwrap は opencode の shell に必要）。
        self._write(".config/opencode/bin/shellwrap", b"#!/bin/sh")
        # 大きいバイナリはイメージのものが使われる（DB の BLOB 上限も守る）。
        self._write(".config/opencode/bin/kubectl",
                    b"x" * (baton.ASSET_MAX_FILE + 1))
        self._write(".config/opencode/opt/usr/bin/jq", b"js")
        self._write(".config/opencode/node_modules/x/index.js", b"js")
        self._write(".config/opencode/backups/old.json", b"old")
        files = {p: d for p, d, _m in baton.seed_config_files()}
        self.assertIn("config/opencode.json", files)
        self.assertIn("config/skills/a.md", files)
        self.assertIn("config/bin/shellwrap", files)
        self.assertNotIn("config/bin/kubectl", files)
        self.assertNotIn("config/opt/usr/bin/jq", files)
        self.assertNotIn("config/node_modules/x/index.js", files)
        self.assertNotIn("config/backups/old.json", files)

    def test_state_tree_per_pod_and_excludes_runtime(self):
        self._write(".local/state/opencode/pods/docs/secrets/A", b"secret")
        self._write(".local/state/opencode/pods/docs/opencode/pod.password", b"pw")
        self._write(".local/state/opencode/pods/docs/opencode/pty/1.sock", b"x")
        self._write(".local/state/opencode/pods/other/secrets/B", b"other")
        files = {p: d for p, d, _m in baton.seed_state_files("docs")}
        self.assertIn("state/pods/docs/secrets/A", files)
        self.assertIn("state/pods/docs/opencode/pod.password", files)
        self.assertNotIn("state/pods/docs/opencode/pty/1.sock", files)
        self.assertNotIn("state/pods/other/secrets/B", files)

    def test_state_tree_rejects_main(self):
        with self.assertRaises(baton.RelayError):
            baton.seed_state_files("main")

    def test_db_used_when_local_absent(self):
        # main のファイルが無い（pod から baton が動く）ときは DB から読む。
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "asset_get_many",
                                  return_value=[("config/a.json", b"{}",
                                                 0o644)]) as get:
            files = {p: d for p, d, _m in baton.seed_config_files()}
        self.assertEqual(files, {"config/a.json": b"{}"})
        get.assert_called_once_with("config/")

    def test_exec_bit_is_kept(self):
        # seed で実行ビットが落ちない（shellwrap が動かなくなる事故の再発防止）。
        path = self._write(".config/opencode/bin/shellwrap", b"#!/bin/sh")
        path.chmod(0o755)
        files = baton.seed_config_files()
        entry = next(f for f in files if f[0] == "config/bin/shellwrap")
        self.assertEqual(entry[2], 0o755)
        data = baton.build_seed_tar([entry])
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            mode = tar.getmember("config/bin/shellwrap").mode
            self.assertEqual(stat.S_IMODE(mode), 0o755)

    def test_local_wins_and_imports_to_db(self):
        self._write(".config/opencode/opencode.json", b"{}")
        with mock.patch.object(baton, "db_enabled", return_value=True), \
                mock.patch.object(baton, "asset_put_many",
                                  return_value=1) as put:
            files = baton.seed_config_files()
        self.assertEqual(len(files), 1)
        put.assert_called_once()
        self.assertEqual(put.call_args[0][0][0][0], "config/opencode.json")
        # 実行ビットも一緒に DB へ入る（0644 のファイルはその値のまま）。
        self.assertEqual(put.call_args[0][0][0][2], 0o644)

    def test_missing_everywhere_is_empty(self):
        self.assertEqual(baton.seed_config_files(), [])
        self.assertIsNone(baton.seed_auth_file())

    def test_auth_file_from_xdg_data_home(self):
        # pod 内のように XDG_DATA_HOME が /data/opencode のときはそこから読む。
        self._write("data/opencode/auth.json", b"authdata")
        self.assertEqual(baton.seed_auth_file(), b"authdata")


class SeedTarTest(unittest.TestCase):
    def test_roundtrip_and_modes(self):
        files = [
            ("config/opencode.json", b"{}"),
            ("state/pods/docs/secrets/A", b"secret"),
            ("state/pods/docs/opencode/pod.password", b"pw"),
        ]
        data = baton.build_seed_tar(files)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            names = tar.getnames()
            self.assertEqual(sorted(names), sorted(n for n, _ in files))
            self.assertEqual(tar.extractfile("config/opencode.json").read(), b"{}")
            mode = tar.getmember("state/pods/docs/secrets/A").mode
            self.assertEqual(stat.S_IMODE(mode), 0o600)
            mode = tar.getmember("config/opencode.json").mode
            self.assertEqual(stat.S_IMODE(mode), 0o644)

    def test_mode_zero_falls_back_to_644(self):
        # mode 不明（旧 DB の 0・2つ組）は従来どおり 0644。
        data = baton.build_seed_tar([("config/x", b"x", 0),
                                     ("config/y", b"y")])
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.assertEqual(stat.S_IMODE(tar.getmember("config/x").mode), 0o644)
            self.assertEqual(stat.S_IMODE(tar.getmember("config/y").mode), 0o644)

    def test_skips_unsafe_names(self):
        data = baton.build_seed_tar([("../evil", b"x"), ("/abs", b"y"),
                                     ("", b"z"), ("config/ok", b"ok")])
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.assertEqual(tar.getnames(), ["config/ok"])


class PodSeedTest(unittest.TestCase):
    def setUp(self):
        self.applied = []
        self.runs = []
        self.deleted = []
        self.seed_pod = None  # 既存の seed pod（残骸・他 pod の seed 中）

        def fake_run(args, timeout=60, input_data=None):
            self.runs.append((list(args), input_data))
            return ""

        def fake_apply(obj):
            self.applied.append(obj)
            self.seed_pod = {"status": {"phase": "Running"}}
            return "ok"

        def fake_delete(kind, name):
            self.deleted.append((kind, name))
            self.seed_pod = None
            return "deleted"

        def fake_get(kind, name):
            if kind == "pod" and name.endswith("-seed"):
                return self.seed_pod
            return {"status": {"phase": "Running"}}

        self.patches = [
            mock.patch.object(baton, "kubectl_apply", side_effect=fake_apply),
            mock.patch.object(baton, "kubectl_run", side_effect=fake_run),
            mock.patch.object(baton, "kubectl_delete", side_effect=fake_delete),
            mock.patch.object(baton, "kubectl_get", side_effect=fake_get),
            mock.patch.object(baton, "_wait_for", return_value=True),
            mock.patch.object(baton, "seed_config_files",
                              return_value=[("config/a.json", b"{}")]),
            mock.patch.object(baton, "seed_state_files",
                              return_value=[("state/pods/docs/secrets/A",
                                             b"secret")]),
            mock.patch.object(baton, "seed_auth_file", return_value=b"auth"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_seeds_and_cleans_up(self):
        warnings = baton.pod_seed("docs", image="img:2")
        self.assertEqual(warnings, [])
        # seed pod は data PVC をマウントする。
        spec = self.applied[0]
        self.assertEqual(spec["kind"], "Pod")
        self.assertEqual(spec["metadata"]["name"], "opencode-backend-docs-seed")
        self.assertEqual(spec["spec"]["containers"][0]["image"], "img:2")
        self.assertEqual(spec["spec"]["volumes"][0]["persistentVolumeClaim"],
                         {"claimName": "opencode-backend-docs-data"})
        # tar を PVC のルートへ、auth.json は無いときだけ書く。
        execs = [(args, data) for args, data in self.runs
                 if args and args[0] == "exec"]
        tar_args, tar_input = next(r for r in execs if "tar" in r[0])
        self.assertEqual(tar_args[:4], ["exec", "-i",
                                        "opencode-backend-docs-seed", "--"])
        self.assertIn("-C", tar_args)
        with tarfile.open(fileobj=io.BytesIO(tar_input)) as tar:
            self.assertEqual(sorted(tar.getnames()),
                             ["config/a.json", "state/pods/docs/secrets/A"])
        auth_args, auth_input = next(r for r in execs if "sh" in r[0])
        guard = auth_args[auth_args.index("-c") + 1]
        self.assertIn("/data/opencode/opencode/auth.json", guard)
        self.assertIn("cat >", guard)
        self.assertEqual(auth_input, b"auth")
        self.assertEqual(self.deleted, [("pod", "opencode-backend-docs-seed")])

    def test_timeout_raises_and_cleans_up(self):
        with mock.patch.object(baton, "_wait_for", return_value=False):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.pod_seed("docs")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(self.deleted, [("pod", "opencode-backend-docs-seed")])

    def test_rejects_main(self):
        with self.assertRaises(baton.RelayError):
            baton.pod_seed("main")
        self.assertEqual(self.applied, [])

    def test_stale_seed_pod_deleted_before_apply(self):
        # 前回の残骸（Running のまま）があると apply が既存 pod への patch に
        # なり Forbidden。先に消してから作り直す。
        self.seed_pod = {"status": {"phase": "Running"}}
        warnings = baton.pod_seed("docs", image="img:2")
        self.assertEqual(warnings, [])
        self.assertEqual(len(self.applied), 1)
        self.assertEqual(
            self.deleted,
            [("pod", "opencode-backend-docs-seed")] * 2)

    def test_failed_seed_pod_cleaned_before_apply(self):
        self.seed_pod = {"status": {"phase": "Failed"}}
        warnings = baton.pod_seed("docs", image="img:2")
        self.assertEqual(warnings, [])
        self.assertEqual(len(self.applied), 1)
        self.assertEqual(
            self.deleted,
            [("pod", "opencode-backend-docs-seed")] * 2)

    def test_waits_for_other_pods_seed_without_deleting_it(self):
        # 別の baton pod が seed 中（消えるのを待って終わる）なら、その pod を
        # 消さずに自分も seed する。
        self.seed_pod = {"status": {"phase": "Running"}}

        def fake_wait(cond, deadline, interval, what):
            if what == "seed pod の終了待ち" and self.seed_pod is not None:
                self.seed_pod = None  # 他の pod が seed を終えて消した
            return True

        with mock.patch.object(baton, "_wait_for", side_effect=fake_wait):
            warnings = baton.pod_seed("docs", image="img:2")
        self.assertEqual(warnings, [])
        self.assertEqual(len(self.applied), 1)
        # 自分の seed pod の後始末の1回だけ（他の pod の pod は消さない）。
        self.assertEqual(self.deleted,
                         [("pod", "opencode-backend-docs-seed")])

    def test_unremovable_stale_seed_pod_raises(self):
        # 古い seed pod が消せないままなら seed を諦めて 503。
        self.seed_pod = {"status": {"phase": "Running"}}

        def fake_wait(cond, deadline, interval, what):
            return what == "seed pod の終了待ち"  # 削除待ちだけ失敗にする

        with mock.patch.object(baton, "_wait_for", side_effect=fake_wait):
            with self.assertRaises(baton.RelayError) as ctx:
                baton.pod_seed("docs", image="img:2")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(self.applied, [])


class PasswordTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.base = pathlib.Path(self.d.name) / "pods"
        self.patch = mock.patch.object(baton, "POD_PASSWORD_BASE", self.base)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_creates_and_reuses(self):
        first = baton.ensure_pod_password("docs")
        self.assertTrue(first)
        path = self.base / "docs" / "opencode" / "pod.password"
        self.assertTrue(path.is_file())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(path.read_text(encoding="utf-8"), first)
        # 2回目は同じ値を再利用する（PVC とずれないように）。
        self.assertEqual(baton.ensure_pod_password("docs"), first)


class PodSyncTest(unittest.TestCase):
    def test_sync_writes_file_into_running_pod(self):
        runs = []
        with mock.patch.object(baton, "_pod_is_running", return_value=True), \
                mock.patch.object(baton, "kubectl_run",
                                  side_effect=lambda args, **kw:
                                  runs.append((args, kw.get("input_data"))) or ""):
            warning = baton.secret_sync_pod("docs", "A", "value")
        self.assertIsNone(warning)
        args, data = runs[0]
        self.assertEqual(args[:3], ["exec", "-i", "deploy/opencode-backend-docs"])
        self.assertIn("chmod 600", args[-1])
        self.assertIn("/data/opencode/state/pods/docs/secrets/A", args[-1])
        self.assertEqual(data, b"value")

    def test_sync_delete_and_skips(self):
        runs = []
        with mock.patch.object(baton, "_pod_is_running", return_value=True), \
                mock.patch.object(baton, "kubectl_run",
                                  side_effect=lambda args, **kw:
                                  runs.append(args) or ""):
            baton.secret_sync_pod("docs", "A", delete=True)
        self.assertIn("rm -f", runs[0][-1])
        # main（当面 NFS 共有）と停止中 pod は何もしない。
        with mock.patch.object(baton, "kubectl_run") as run:
            self.assertIsNone(baton.secret_sync_pod("main", "A", "v"))
            run.assert_not_called()
        with mock.patch.object(baton, "_pod_is_running", return_value=False):
            self.assertIsNone(baton.secret_sync_pod("docs", "A", "v"))

    def test_requests_merged_from_pod(self):
        host = [{"name": "A", "reason": "", "requestedBy": "",
                 "directory": "", "requestedAt": 1}]
        pod = [{"name": "B", "reason": "r", "requestedBy": "",
                "directory": "/w", "requestedAt": 2},
               {"name": "A", "reason": "dup", "requestedBy": "",
                "directory": "", "requestedAt": 3}]
        with mock.patch.object(baton, "_read_secret_requests",
                              return_value=list(host)), \
                mock.patch.object(baton, "secret_requests_from_pod",
                                  return_value=list(pod)):
            items = baton._all_secret_requests("docs")
        self.assertEqual([i["name"] for i in items], ["A", "B"])
        self.assertEqual(items[1]["reason"], "r")


class ColdstartSeedTest(unittest.TestCase):
    def test_scale_up_seeds_first(self):
        deploy = {"spec": {"replicas": 0}}
        with mock.patch.object(baton, "kubectl_get", return_value=deploy), \
                mock.patch.object(baton, "kubectl_scale",
                                  return_value="scaled") as scale, \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "pod_seed",
                                  return_value=[]) as seed:
            self.assertTrue(baton._coldstart_scale_up("docs"))
        seed.assert_called_once()
        scale.assert_called_once_with("opencode-backend-docs", 1)

    def test_scale_up_follows_base_image(self):
        # コールドスタートの起動でも base image に追従する（手動起動と同じ扱い）。
        deploy = {"spec": {"replicas": 0}}
        with mock.patch.object(baton, "kubectl_get", return_value=deploy), \
                mock.patch.object(baton, "kubectl_scale",
                                  return_value="scaled"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "pod_seed", return_value=[]), \
                mock.patch.object(baton, "pod_sync_placement", return_value=None), \
                mock.patch.object(baton, "pod_sync_image",
                                  return_value="image を base に追従: a -> b") as sync:
            self.assertTrue(baton._coldstart_scale_up("docs"))
        sync.assert_called_once_with("docs")

    def test_scale_up_continues_when_seed_fails(self):
        deploy = {"spec": {"replicas": 0}}
        with mock.patch.object(baton, "kubectl_get", return_value=deploy), \
                mock.patch.object(baton, "kubectl_scale",
                                  return_value="scaled") as scale, \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "pod_seed",
                                  side_effect=baton.RelayError("boom", 503)):
            self.assertTrue(baton._coldstart_scale_up("docs"))
        scale.assert_called_once()

    def test_set_running_seeds_only_from_stopped(self):
        with mock.patch.object(baton, "kubectl_get",
                              return_value={"spec": {"replicas": 0}}), \
                mock.patch.object(baton, "kubectl_scale",
                                  return_value="scaled"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "coldstart_note"), \
                mock.patch.object(baton, "coldstart_mark"), \
                mock.patch.object(baton, "pod_seed",
                                  return_value=["warn"]) as seed:
            res = baton.pod_set_running("docs", True)
        seed.assert_called_once()
        self.assertEqual(res["notes"], ["warn"])


class AssetDbTest(unittest.TestCase):
    """opencode_assets の DB 層（実 DB は使わず接続を偽物にする）。"""

    class FakeCursor:
        def __init__(self, conn):
            self.conn = conn

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self.conn.calls.append((" ".join(sql.split()), params))
            s = " ".join(sql.split())
            if s.startswith("CREATE TABLE"):
                self.conn.row = None
            elif s.startswith("ALTER TABLE"):
                self.conn.alters.append(s)
            elif s.startswith("SELECT data"):
                value = self.conn.rows.get(params[0])
                self.conn.row = None if value is None else (value,)
            elif s.startswith("SELECT path, data, mode"):
                prefix = params[0]
                limit = params[1] if len(params) > 1 else None
                paths = sorted(p for p in self.conn.rows if p.startswith(
                    prefix[:-1] if prefix.endswith("%") else prefix))
                if limit:
                    paths = paths[:int(limit)]
                self.conn.allrows = [(p, self.conn.rows[p],
                                      self.conn.modes.get(p, 0)) for p in paths]
            elif s.startswith("SELECT path"):
                prefix = params[0]
                limit = params[1] if len(params) > 1 else None
                paths = sorted(p for p in self.conn.rows if p.startswith(
                    prefix[:-1] if prefix.endswith("%") else prefix))
                if limit:
                    paths = paths[:int(limit)]
                self.conn.allrows = [(p,) for p in paths]
            elif s.startswith("INSERT"):
                self.conn.rows[params[0]] = params[1]
                self.conn.modes[params[0]] = params[2]
                self.conn.row = None
            elif s.startswith("DELETE"):
                self.conn.rows.pop(params[0], None)
                self.conn.row = None
            else:
                raise AssertionError(f"unexpected SQL: {sql}")

        def executemany(self, sql, items):
            self.conn.calls.append((" ".join(sql.split()), items))
            for item in items:
                path, data = item[0], item[1]
                mode = item[2] if len(item) > 2 else 0
                self.conn.rows[path] = data
                self.conn.modes[path] = mode

        def fetchone(self):
            return self.conn.row

        def fetchall(self):
            return self.conn.allrows

    class FakeConn:
        def __init__(self):
            self.rows = {}
            self.modes = {}
            self.alters = []
            self.calls = []
            self.row = None
            self.allrows = []

        def cursor(self):
            return AssetDbTest.FakeCursor(self)

        def ping(self, reconnect=True):
            pass

        def close(self):
            pass

    def setUp(self):
        self.conn = self.FakeConn()
        self.patch = mock.patch.object(baton, "_db_begin", return_value=self.conn)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.schema_patch = mock.patch.dict(baton._DB, {"schema": False})
        self.schema_patch.start()
        self.addCleanup(self.schema_patch.stop)

    def test_put_get_roundtrip(self):
        baton.asset_put("config/a.json", b"{}")
        self.assertEqual(baton.asset_get("config/a.json"), b"{}")
        self.assertIsNone(baton.asset_get("config/none.json"))
        sqls = [c[0] for c in self.conn.calls]
        self.assertTrue(any(s.startswith("INSERT INTO opencode_assets")
                            for s in sqls))
        self.assertTrue(any(s.startswith("SELECT data FROM opencode_assets")
                            for s in sqls))

    def test_put_many_and_list(self):
        baton.asset_put_many([("state/pods/docs/secrets/A", b"a"),
                              ("state/pods/docs/secrets/B", b"b"),
                              ("config/x.json", b"x")])
        self.assertEqual(baton.asset_get("state/pods/docs/secrets/A"), b"a")
        listed = baton.asset_list("state/pods/docs/")
        self.assertEqual(listed, ["state/pods/docs/secrets/A",
                                  "state/pods/docs/secrets/B"])
        self.assertEqual(baton.asset_list("state/pods/docs/", limit=1),
                         ["state/pods/docs/secrets/A"])

    def test_schema_creates_asset_table(self):
        baton._db_schema(self.conn)
        created = [c[0] for c in self.conn.calls
                   if c[0].startswith("CREATE TABLE")]
        self.assertEqual(len(created), 1)
        self.assertIn("opencode_assets", created[0])
        self.assertIn("MEDIUMBLOB", created[0])
        # 2回目は作らない。
        baton._db_schema(self.conn)
        self.assertEqual(len([c for c in self.conn.calls
                              if c[0].startswith("CREATE TABLE")]), 1)

    def test_mode_roundtrip(self):
        # 実行ビットは DB を経由しても落ちない（pod から pod を作る経路のため）。
        baton.asset_put_many([("config/bin/shellwrap", b"#!/bin/sh", 0o755),
                              ("config/a.json", b"{}")])
        by_path = {p: (d, m) for p, d, m in baton.asset_get_many("config/")}
        self.assertEqual(by_path["config/bin/shellwrap"],
                         (b"#!/bin/sh", 0o755))
        self.assertEqual(by_path["config/a.json"][1], 0)
        # 2つ組（旧形式）も保存できる。
        baton.asset_put("state/x", b"v")
        self.assertEqual(baton.asset_get("state/x"), b"v")
        self.assertTrue(any("mode=VALUES(mode)" in c[0] for c in self.conn.calls))

    def test_schema_adds_mode_column_once(self):
        baton._db_schema(self.conn)
        baton._db_schema(self.conn)
        alters = [c[0] for c in self.conn.calls if c[0].startswith("ALTER TABLE")]
        self.assertEqual(len(alters), 1)
        self.assertIn("mode", alters[0])

    def test_no_settings_is_503(self):
        with mock.patch.object(baton, "db_settings", return_value=None):
            with self.assertRaises(baton.RelayError) as ctx:
                baton._db_connect_raw()
        self.assertEqual(ctx.exception.status, 503)


class SourceWiringTest(unittest.TestCase):
    def test_no_nfs_in_pod_template(self):
        self.assertNotIn('"nfs"', json.dumps(baton._pod_template_spec("docs")))

    def test_bootstrap_command_parses(self):
        # 複数コマンドの連結で `}` の後ろに区切りが無いと dash で
        # "Syntax error: word unexpected" になる（v0.10.331 の不具合）。
        import subprocess
        script = baton._pod_bootstrap_command("docs")[2]
        proc = subprocess.run(["sh", "-n"], input=script,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("}; if", script)

    def test_import_flag(self):
        self.assertIn("--import-opencode-assets", SOURCE)
        self.assertIn("def import_opencode_assets", SOURCE)


class PodDeleteTest(unittest.TestCase):
    def test_shared_pvc_is_kept_when_discarding(self):
        deploy = {"spec": {"template": {"spec": {"volumes": [
            {"name": "data", "persistentVolumeClaim":
             {"claimName": "opencode-backend-docs-data"}},
            {"name": "workspace", "persistentVolumeClaim":
             {"claimName": "opencode-backend-docs-workspace"}},
            {"name": "config-gh", "persistentVolumeClaim":
             {"claimName": baton.GH_PVC_NAME}},
        ]}}}}
        deleted = []
        with mock.patch.object(baton, "kubectl_get", return_value=deploy), \
                mock.patch.object(baton, "kubectl_scale", return_value="ok"), \
                mock.patch.object(baton, "kubectl_delete",
                                  side_effect=lambda kind, name:
                                  deleted.append((kind, name)) or "deleted"), \
                mock.patch.object(baton, "pods_invalidate"), \
                mock.patch.object(baton, "read_backends_raw", return_value=None):
            res = baton.pod_delete("docs", keep_pvc=False, unregister=False)
        self.assertIn(("pvc", "opencode-backend-docs-data"), deleted)
        self.assertIn(("pvc", "opencode-backend-docs-workspace"), deleted)
        self.assertNotIn(("pvc", baton.GH_PVC_NAME), deleted)
        self.assertTrue(any("共有 pvc" in note for note in res["notes"]))


if __name__ == "__main__":
    unittest.main()
