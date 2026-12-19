#!/usr/bin/env python3
"""利用統計の監査（UX 改善の材料集め）。

使い方:
    scripts/audit-usage.py [usage.json のパス] [--baton バトンのパス]

出力:
  - 窓（期間・件数）
  - 日別推移（主要キー）
  - 上位フローと直後の遷移（30秒以内）
  - USAGE_LABELS のうち窓内で0回のキー（削除候補。ラベル残骸の切り分けは人間）
  - 低回数（1〜9回）のキー

usage.json の取得（ホスト側）:
    ssh kigawa@<host> "cat ~/.config/baton/usage.json" > /tmp/usage.json
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import re
import sys
from pathlib import Path

JST = datetime.timezone(datetime.timedelta(hours=9))
FOCUS_DAYS = 8
TOP_EVENTS = ("ui:session-select", "ui:send", "ui:advance", "ui:q-answer",
              "ui:project-toggle", "ui:flat", "ui:menu", "ui:archive",
              "ui:session-create")


def usage_labels(baton: Path) -> dict[str, str]:
    """baton の USAGE_LABELS から {キー: 表示名} を作る。"""
    src = baton.read_text(encoding="utf-8")
    start = src.index("const USAGE_LABELS")
    end = src.index("};", start)
    return dict(re.findall(r'"([^"]+)":\s*"([^"]+)"', src[start:end]))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="baton 利用統計の監査")
    parser.add_argument("usage", nargs="?", default="/tmp/usage.json",
                        help="usage.json のパス")
    parser.add_argument("--baton", default=None,
                        help="baton 本体のパス（USAGE_LABELS 抽出用。既定はリポジトリ直下）")
    args = parser.parse_args(argv)

    usage_path = Path(args.usage)
    if not usage_path.exists():
        print(f"usage.json がありません: {usage_path}", file=sys.stderr)
        return 1
    baton = Path(args.baton) if args.baton else Path(__file__).resolve().parents[1] / "baton"

    items = json.loads(usage_path.read_text(encoding="utf-8"))
    if not items:
        print("usage が空です")
        return 0

    def jst(t_ms: float) -> datetime.datetime:
        return datetime.datetime.fromtimestamp(t_ms / 1000, JST)

    total = collections.Counter(x["k"] for x in items)
    print(f"窓: {jst(items[0]['t']):%m/%d %H:%M} → {jst(items[-1]['t']):%m/%d %H:%M}"
          f"  ({len(items)}件, {len(total)}キー)")

    # --- 日別推移（直近 FOCUS_DAYS 日） ---
    days: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for x in items:
        days[jst(x["t"]).strftime("%m/%d")][x["k"]] += 1
    recent = sorted(days)[-FOCUS_DAYS:]
    print(f"\n日別（直近{len(recent)}日）: " + " ".join(f"{d:>5}" for d in recent))
    for key in TOP_EVENTS:
        row = [days[d].get(key, 0) for d in recent]
        if any(row):
            print(f"  {key:<20}" + " ".join(f"{n:5d}" for n in row))

    # --- 直後の遷移（30秒以内） ---
    trans: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for a, b in zip(items, items[1:]):
        if b["t"] - a["t"] <= 30000:
            trans[a["k"]][b["k"]] += 1
    print("\n直後30秒の遷移（上位キーごとに上位4）:")
    for key in TOP_EVENTS:
        top = trans.get(key)
        if top:
            print(f"  {key:<20}" + ", ".join(f"{k}×{n}" for k, n in top.most_common(4)))

    # --- ラベルあり × 0回（削除候補の一次リスト） ---
    labels = usage_labels(baton)
    zero = [k for k in sorted(labels) if not total.get(k)]
    print(f"\nUSAGE_LABELS({len(labels)}キー) のうち窓内0回: {len(zero)}件")
    for key in zero:
        print(f"  {key:<26} {labels[key]}")

    low = [(k, n) for k, n in sorted(total.items(), key=lambda kv: kv[1]) if 0 < n < 10]
    print(f"\n1〜9回: {len(low)}件")
    for key, n in low:
        print(f"  {key:<26} {n}   {labels.get(key, '（ラベルなし＝削除済み等）')}")

    # --- 参考: 0回だがラベルが消えているキー（過去に削除した機能の記録） ---
    orphan = [k for k in total if k not in labels]
    if orphan:
        print(f"\nラベルなしで記録が残るキー: {', '.join(sorted(orphan))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
