#!/usr/bin/env python3
"""この PC の ~/dev のリポジトリから、k8s 版 baton の clone 対応表を作り直して登録する。

k8s 版 baton には ~/dev のチェックアウトが無いため、pod に無い作業ディレクトリを自動 clone
するときの clone 元(remote / URL / ブランチ)を、DB の state/clone-sources.json から引く。
新しいリポジトリを ~/dev に足したら、このスクリプトを実行する(worktree は本体があれば不要)。

使い方:
  scripts/sync-clone-sources.py            # 作り直して登録
  scripts/sync-clone-sources.py --dry-run  # 件数だけ見る(登録しない)

認証情報つきの URL・https 以外は登録しない。kubectl は --context prod を使う。
"""
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = os.environ.get("BATON_DEV_ROOT", "/home/kigawa/dev")
NS = os.environ.get("BATON_NAMESPACE", "kigawa-net-opencode")
CTX = os.environ.get("BATON_KUBECTL_CONTEXT", "prod")
ASSET = "state/clone-sources.json"
MAX_DEPTH = 3

PUT = """
import importlib.machinery, importlib.util, sys, json
l = importlib.machinery.SourceFileLoader("b", "/usr/local/bin/baton")
sp = importlib.util.spec_from_loader("b", l)
b = importlib.util.module_from_spec(sp)
sys.modules["b"] = b
l.exec_module(b)
data = open("/tmp/clone-sources.json", "rb").read()
json.loads(data)
b.asset_put("%s", data)
print("登録:", len(json.loads(b.asset_get("%s"))), "件")
""" % (ASSET, ASSET)


def git(path, *args):
    r = subprocess.run(["git", "-C", path, *args], capture_output=True, timeout=10)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""


def scan():
    out, skipped = {}, 0
    for dp, dn, fn in os.walk(ROOT):
        depth = dp[len(ROOT):].count("/")
        if dp != ROOT and (".git" in dn or ".git" in fn):
            for remote in ("github", "origin"):
                url = git(dp, "remote", "get-url", remote)
                if url.startswith("https://") and "@" not in urllib.parse.urlsplit(url).netloc:
                    out[dp] = {"remote": remote, "url": url,
                               "branch": git(dp, "symbolic-ref", "--short", "HEAD")}
                    break
            else:
                skipped += 1
            dn[:] = []  # リポジトリの中は潜らない
            continue
        if depth >= MAX_DEPTH or os.path.basename(dp).startswith(".") \
                or os.path.basename(dp) == "node_modules":
            dn[:] = []
    return out, skipped


def kubectl(*args):
    return subprocess.run(["kubectl", "--context", CTX, "-n", NS, *args],
                          capture_output=True, text=True, timeout=120)


def main():
    table, skipped = scan()
    worktrees = sum(1 for p in table if "-wt-" in p or "/.wt-" in p)
    print(f"{len(table)} 件(worktree {worktrees} 件、https の remote が無く除外 {skipped} 件)")
    if "--dry-run" in sys.argv:
        return 0
    pod = kubectl("get", "pod", "-l", "app=baton", "-o", "name").stdout.split()
    if not pod:
        print("baton の pod が見つかりません", file=sys.stderr)
        return 1
    pod = pod[0].split("/")[-1]
    with tempfile.TemporaryDirectory() as tmp:
        src, put = os.path.join(tmp, "s.json"), os.path.join(tmp, "put.py")
        json.dump(table, open(src, "w", encoding="utf-8"), ensure_ascii=False)
        open(put, "w").write(PUT)
        for local, remote in ((src, "/tmp/clone-sources.json"), (put, "/tmp/put.py")):
            r = kubectl("cp", local, f"{pod}:{remote}")
            if r.returncode:
                print(r.stderr, file=sys.stderr)
                return 1
        r = kubectl("exec", pod, "--", "python3", "/tmp/put.py")
        print(r.stdout.strip())
        if r.returncode:
            print(r.stderr, file=sys.stderr)
        return r.returncode


if __name__ == "__main__":
    sys.exit(main())
