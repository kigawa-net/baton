#!/usr/bin/env python3
"""利用統計の監査（UX 改善の材料集め）。

使い方:
    scripts/audit-usage.py [usage.json のパス] [--baton バトンのパス]
    scripts/audit-usage.py usage.json --save snap.json     # 現在を保存
    scripts/audit-usage.py usage.json --compare snap.json  # 前回と比較（効果測定）

出力:
  - 窓（期間・件数）
  - 日別推移（主要キー）
  - 上位フローと直後の遷移（30秒以内）
  - USAGE_LABELS のうち窓内で0回のキー（削除候補。ラベル残骸の切り分けは人間）
  - 低回数（1〜9回）のキー

usage.json の取得（ホスト側）:
    ssh kigawa@<host> "cat ~/.config/baton/usage.json" > /tmp/usage.json

最終更新が古いときは:
    警告が出る。journal で次の2つを見る（切り分け）:
      1. `grep -c 'tail=1'`      … ポーリング（閲覧）。動いていればブラウザは開いている。
      2. `grep -c 'POST /usage'` … 操作の記録。0なら「操作していない」
                                   （実行中の待機でも起きる）。動いているのに
                                   usage.json が止まっていれば記録経路の障害。
      両方0なら「UI 未使用」。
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


def disabled_buttons(baton: Path) -> set[str]:
    """初期状態で disabled のボタン id。

    これらは条件が揃うまで押せない（送信待ちが無いと `ui:inbox` のように0回が
    当たり前）ので、「使えるのに使われない」＝真の削除候補と区別して数える。
    """
    src = baton.read_text(encoding="utf-8")
    return {
        m.group(1)
        for m in re.finditer(r"<button[^>]*\bid=\"([a-z0-9-]+)\"[^>]*>", src)
        if "disabled" in m.group(0)
    }


def usage_limit(baton: Path) -> int | None:
    """baton の USAGE_LOG_MAX（サーバーが保持する件数の上限）を読む。

    上限に達すると `log[-USAGE_LOG_MAX:]` で古い記録から落ちるため、
    窓の開始がずれて「0回」判定が崩れる（低頻度機能が0回に見える）。
    """
    m = re.search(r"^USAGE_LOG_MAX = (\d+)", baton.read_text(encoding="utf-8"), re.M)
    return int(m.group(1)) if m else None


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="baton 利用統計の監査")
    parser.add_argument("usage", nargs="?", default="/tmp/usage.json",
                        help="usage.json のパス")
    parser.add_argument("--baton", default=None,
                        help="baton 本体のパス（USAGE_LABELS 抽出用。既定はリポジトリ直下）")
    parser.add_argument("--save", metavar="SNAP",
                        help="現在の usage をスナップショットとして保存する")
    parser.add_argument("--compare", metavar="SNAP",
                        help="前回のスナップショットと比較する（新機能の初使用・増減が分かる）")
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
    # 上限に達すると古い記録から落ち（`log[-USAGE_LOG_MAX:]`）、窓の開始がずれて
    # 「0回」判定が崩れる。落ち始めた後の監査は判断を誤らせるので先に警告する。
    limit = usage_limit(baton)
    if limit:
        if len(items) >= limit * 0.8:
            print(f"⚠ usage が上限（{limit}件）の {len(items)}/{limit}。"
                  "古い記録から落ち始めると窓の開始がずれ、0回判定が崩れる")
        oldest = jst(items[0]["t"])
        expected = datetime.datetime.now(JST) - datetime.timedelta(days=FOCUS_DAYS)
        if oldest > expected + datetime.timedelta(days=1):
            print(f"⚠ 窓の開始（{oldest:%m/%d}）が想定（{expected:%m/%d}）より新しい。"
                  "古い記録が上限で既に落ちている可能性（0回の判定は使えない）")
    # 記録が止まっていないか（UI 未使用／記録障害の切り分け材料）
    age_min = (datetime.datetime.now(JST)
               - datetime.datetime.fromtimestamp(items[-1]["t"] / 1000, JST)).total_seconds() / 60
    if age_min >= 30:
        print(f"⚠ 最終記録から {age_min:.0f} 分経過（journal の tail=1 と "
              "POST /usage の有無で、UI 未使用・実行中の待機・記録障害を切り分ける）")
    else:
        print(f"最終記録: {age_min:.0f} 分前")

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

    # --- 時間帯別（JST）。利用が深夜に集中しているため、UI を足すなら
    #     どの時間帯の人が見るのかを先に分かるようにする（v0.10.489）。 ---
    labels = usage_labels(baton)
    hours = collections.Counter(jst(x["t"]).hour for x in items)
    peak = max(hours, key=lambda h: hours[h]) if hours else None
    night = sum(hours.get(h, 0) for h in range(0, 6))
    day = sum(hours.get(h, 0) for h in range(6, 18))
    evening = sum(hours.get(h, 0) for h in range(18, 24))
    print(f"\n時間帯別（JST、深夜0-5時 {night} / 日中6-17時 {day} / 夜18-23時 {evening}）"
          + (f"、ピーク {peak:02d}時" if peak is not None else ""))
    for hour in range(24):
        n = hours.get(hour, 0)
        if n:
            print(f"  {hour:02d}時 {n:5d} " + "█" * max(1, round(n * 40 / max(hours.values()))))

    # --- 深夜（0-5時）に偏っている操作。深夜39%という利用の偏りから、
    #     どの操作が深夜に集中しているかで、時間帯特化の改善を検討する（v0.10.491）。 ---
    night_keys: collections.Counter = collections.Counter()
    day_keys: collections.Counter = collections.Counter()
    for x in items:
        hour = jst(x["t"]).hour
        (night_keys if hour < 6 else day_keys if hour < 18 else night_keys)[x["k"]] += 1
    skewed = [(k, night_keys[k], day_keys[k]) for k in set(night_keys) | set(day_keys)
              if night_keys[k] + day_keys[k] >= 30
              and night_keys[k] / (night_keys[k] + day_keys[k]) >= 0.65]
    if skewed:
        print("\n深夜0-5時に偏っている操作（深夜率65%以上・30件以上）:")
        for key, n_count, d_count in sorted(skewed, key=lambda kv: -kv[1]):
            total_count = n_count + d_count
            print(f"  {key:<26} 深夜{n_count:4d} / 日中{d_count:4d}"
                  f"  深夜率 {n_count / total_count * 100:.0f}%"
                  f"  {labels.get(key, '')}")
    else:
        print("\n深夜0-5時に偏った操作は無し（深夜率65%以上・30件以上）")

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
    zero = [k for k in sorted(labels) if not total.get(k)]
    gated = disabled_buttons(baton)
    print(f"\nUSAGE_LABELS({len(labels)}キー) のうち usage 全体で0回: {len(zero)}件")
    for key in zero:
        # 初期 disabled は条件が揃うまで押せないので、真の削除候補と区別する。
        note = "（初期 disabled＝条件が揃うまで押せない）" if key[3:] in gated else ""
        print(f"  {key:<26} {labels[key]}{note}")

    low = [(k, n) for k, n in sorted(total.items(), key=lambda kv: kv[1]) if 0 < n < 10]
    print(f"\n1〜9回: {len(low)}件")
    for key, n in low:
        print(f"  {key:<26} {n}   {labels.get(key, '（ラベルなし＝削除済み等）')}")

    # --- 参考: 0回だがラベルが消えているキー（過去に削除した機能の記録） ---
    orphan = [k for k in total if k not in labels]
    if orphan:
        print(f"\nラベルなしで記録が残るキー: {', '.join(sorted(orphan))}")

    # --- スナップショット（効果測定のための前回分） ---
    if args.save:
        Path(args.save).write_text(usage_path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"\nスナップショットを保存: {args.save}")

    # --- 前回比（新機能の初使用と増減） ---
    if args.compare:
        prev_path = Path(args.compare)
        if not prev_path.exists():
            print(f"前回スナップショットがありません: {prev_path}", file=sys.stderr)
            return 1
        prev_items = json.loads(prev_path.read_text(encoding="utf-8"))
        prev_counts = collections.Counter(x["k"] for x in prev_items)
        deltas = [(key, prev_counts.get(key, 0), total.get(key, 0))
                  for key in sorted(set(prev_counts) | set(total))
                  if prev_counts.get(key, 0) != total.get(key, 0)]
        print(f"\n前回比（{prev_path.name}: {len(prev_items)}件 → {len(items)}件）:")
        if not deltas:
            print("  変化なし")
        for key, before, after in sorted(deltas, key=lambda kv: -(kv[2] - kv[1])):
            mark = "★初使用" if before == 0 else "  "
            print(f"  {mark} {key:<26} {before:4d} → {after:4d}  (+{after - before})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
