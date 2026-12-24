#!/usr/bin/env python3
"""journal（baton のログ）の監査。

利用統計（`scripts/audit-usage.py`）が「利用者が何を押したか」を見るのに対し、
こちらは「サーバーがどう動いているか」を見る。467 で手動でやっていた切り分け
（`tail=1` の有無＝閲覧、`POST /usage` の有無＝操作、状態コード、遅いリクエスト）を
自動化する。

使い方:
    scripts/audit-journal.py                        # Pod のログ（kubectl logs --since=24h）
    scripts/audit-journal.py --file access.log      # ログファイル
    scripts/audit-journal.py --host kigawa@192.168.1.242   # ホストの journalctl
    scripts/audit-journal.py --since 6h             # 期間（kubectl / journalctl 両対応）

使い分け（usage 側の警告と合わせて読む）:
    usage が止まっていて tail=1 も POST /usage も 0 …… UI 未使用
    usage が止まっていて tail=1 はあるが POST /usage が 0 …… 見ているだけで操作していない
    両方あるのに usage が止まっている …… 記録経路の障害
"""
from __future__ import annotations

import argparse
import collections
import re
import shutil
import subprocess
import sys

# 例: 21/Dec/2026 21:04:54 "GET /sessions?limit=50 HTTP/1.1" 200 - (3.5s 遅い)
# 日時は「同一秒の同時リクエスト」を数えるために取る（ポーリングの同期検出）。
ACCESS_RE = re.compile(
    r'(\d{2}/\w{3}/\d{4} \d{2}:\d{2}:\d{2}).*?"([A-Z]+) ([^"]+)"\s+(\d{3})\s+-'
    r'\s*(?:\(([\d.]+)s 遅い\))?'
)
# ホストの journalctl は接頭辞が付く（Dec 21 17:05:30 main baton[4085282]: ...）
PREFIX_RE = re.compile(r"^\w{3}\s+\d+\s+\d+:\d+:\d+\s+\S+\s+baton\[\d+\]:\s*")

SLOW_THRESHOLD = 1.0  # この秒数以上を「遅い」と数える


def fetch_pod(since: str) -> str:
    cmd = ["kubectl", "-n", "kigawa-net-opencode", "logs", "deploy/baton",
           f"--since={since}", "--tail=20000"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"kubectl logs に失敗: {proc.stderr.strip()[:300]}")
    return proc.stdout


def fetch_host(host: str, since: str) -> str:
    # journalctl の --since は "24h ago" 形式を要求するので変換する。
    amount = since.rstrip("hmd")
    unit = since[-1] if since[-1:] in "hmd" else "h"
    cmd = ["ssh", "-o", "StrictHostKeyChecking=no", host,
           f"journalctl --user -u baton --since '{amount}{unit} ago' --no-pager"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"journalctl に失敗: {proc.stderr.strip()[:300]}")
    return proc.stdout


def fetch_file(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def parse(lines: list[str]) -> dict:
    status: collections.Counter = collections.Counter()
    methods: collections.Counter = collections.Counter()
    slow: list[tuple[float, str, str]] = []
    errors: list[str] = []
    per_second: collections.Counter = collections.Counter()
    tail_polls = 0
    usage_posts = 0
    wakes = 0
    coldstarts = 0
    for raw in lines:
        line = PREFIX_RE.sub("", raw.rstrip("\n"))
        if "Traceback (most recent call last)" in line or " - ERROR - " in line:
            errors.append(line[:200])
        if "baton coldstart:" in line:
            coldstarts += 1
        if "waking" in line:
            wakes += 1
        m = ACCESS_RE.search(line)
        if not m:
            continue
        at, method, path, code, secs = (m.group(1), m.group(2), m.group(3),
                                        int(m.group(4)), m.group(5))
        status[code] += 1
        methods[method] += 1
        per_second[at] += 1
        if "tail=1" in path:
            tail_polls += 1
        if method == "POST" and path.startswith("/usage"):
            usage_posts += 1
        if secs and float(secs) >= SLOW_THRESHOLD:
            slow.append((float(secs), method, path))
    return {
        "status": status, "methods": methods, "slow": slow, "errors": errors,
        "tail_polls": tail_polls, "usage_posts": usage_posts,
        "wakes": wakes, "coldstarts": coldstarts, "per_second": per_second,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="baton の journal 監査")
    ap.add_argument("--file", help="ログファイルを読む（kubectl / ssh を使わない）")
    ap.add_argument("--host", help="ssh先（journalctl を実行するホスト）")
    ap.add_argument("--since", default="24h", help="期間（既定 24h）")
    args = ap.parse_args(argv)

    if args.file:
        text = fetch_file(args.file)
    elif args.host:
        text = fetch_host(args.host, args.since)
    else:
        if not shutil.which("kubectl"):
            raise SystemExit("kubectl が無いので --file か --host を指定してください")
        text = fetch_pod(args.since)

    lines = text.splitlines()
    if not lines:
        print("ログが空です（期間を見直すか、対象が動いていない）")
        return 0

    r = parse(lines)
    total = sum(r["status"].values())
    print(f"ログ: {len(lines)} 行、アクセス {total} 件（{args.since}）")
    print("\n状態コード: " + "  ".join(
        f"{code}×{n}" + (" ← waking" if code == 503 else "")
        for code, n in sorted(r["status"].items(), key=lambda kv: -kv[1])))

    print(f"\n閲覧の tail=1 ポーリング: {r['tail_polls']} 件")
    print(f"操作の POST /usage   : {r['usage_posts']} 件")
    # 467 の切り分け（usage 停止時の判定）
    print("  → " + (
        "UI 未使用（閲覧も操作も無い）"
        if r["tail_polls"] == 0 and r["usage_posts"] == 0 else
        "閲覧のみ（操作していない・実行中の待機でも起きる）"
        if r["usage_posts"] == 0 else
        "操作あり（usage が止まっていれば記録経路の障害）"
    ))

    if r["coldstarts"]:
        print(f"\nコールドスタート（アイドル停止）: {r['coldstarts']} 回")
    if r["wakes"]:
        print(f"waking（停止中の pod を起こした）: {r['wakes']} 回")

    # --- 同一秒の同時リクエスト。ポーリングが固定周期で揃うと上流に同時到着し、
    #     応答が遅延する（v0.10.494 でジッターを追加する前の実測:
    #     2026-12-22 02:11:01 に /messages が10回同時・最大20.7秒）。 ---
    burst = sorted(((n, at) for at, n in r["per_second"].items() if n >= 5),
                   reverse=True)
    if burst:
        print(f"\n同一秒の同時リクエスト（5回以上）: {len(burst)} 秒")
        for n, at in burst[:6]:
            print(f"  {n:3d} 回  {at}")
    else:
        print("\n同一秒の同時リクエスト（5回以上）: 無し（ポーリングが分散している）")

    if r["slow"]:
        print(f"\n遅いリクエスト（{SLOW_THRESHOLD}秒以上）: {len(r['slow'])} 件")
        # 同じパスはまとめる（sessionID が付くので末尾を削る）
        grouped: collections.Counter = collections.Counter()
        worst: dict[str, float] = {}
        for secs, method, path in r["slow"]:
            key = path.split("?")[0]
            grouped[key] += 1
            worst[key] = max(worst.get(key, 0.0), secs)
        for key, n in grouped.most_common(8):
            print(f"  {n:3d} 回・最大 {worst[key]:5.1f}s  {key}")
    else:
        print(f"\n遅いリクエスト（{SLOW_THRESHOLD}秒以上）: 無し")

    if r["errors"]:
        print(f"\nエラー行: {len(r['errors'])} 件（先頭3件）")
        for line in r["errors"][:3]:
            print(f"  {line}")
    else:
        print("\nエラー行: 無し")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
