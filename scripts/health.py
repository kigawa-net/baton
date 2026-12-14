#!/usr/bin/env python3
"""baton の稼働確認。/health を叩いて、動いている版とリポジトリの版を比べる。

終了コード:
  0  正常（opencode に繋がらないときは警告だけ出す。--strict で失敗扱い）
  1  応答がない・応答が壊れている
  2  版がずれている（自動更新待ち・再起動待ち）

依存は Python 3 の標準ライブラリだけ。systemd のタイマーからも、手でも使える。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8788


def repo_version(root: Path = ROOT) -> str:
    """このチェックアウトの baton が名乗る版。読めなければ空文字。"""
    try:
        text = (root / "baton").read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        if line.startswith("VERSION = "):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def config_host_port(config_path: Path) -> tuple[str, int]:
    """設定から待ち受け先を読む。全体待ち受けは 127.0.0.1 に読み替える。"""
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    host = str(cfg.get("host") or "127.0.0.1")
    if host in ("0.0.0.0", "::", "[::]"):
        host = "127.0.0.1"
    try:
        port = int(cfg.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    return host, port


def fetch_health(url: str, timeout: float = 5.0) -> dict[str, Any]:
    """GET /health の本文を辞書で返す。到達できない・JSON でないときは例外。"""
    request = urllib.request.Request(url, headers={"User-Agent": "baton-health"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("本文が JSON オブジェクトではありません")
    return data


def check(url: str, expected: str, timeout: float = 5.0) -> tuple[int, dict[str, Any]]:
    """1回の確認。戻り値は (終了コード, 表示用の結果)。"""
    try:
        data = fetch_health(url, timeout)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        return 1, {"status": "down", "url": url, "error": str(reason)}

    running = str(data.get("version") or "")
    opencode = data.get("opencode") if isinstance(data.get("opencode"), dict) else {}
    result = {
        "status": "ok",
        "url": url,
        "version": running,
        "expected": expected,
        "opencode": {"ok": bool(opencode.get("ok")), "error": opencode.get("error") or "",
                     "version": opencode.get("version") or ""},
        "update": data.get("update") if isinstance(data.get("update"), dict) else {},
    }
    if expected and running and running != expected:
        result["status"] = "stale"
        return 2, result
    return 0, result


def describe(result: dict[str, Any]) -> str:
    """1行の説明。ログでも目視でも読める形にする。"""
    status = result.get("status")
    if status == "down":
        return f"baton 応答なし {result.get('url')}: {result.get('error')}"
    opencode = result.get("opencode") or {}
    if not opencode.get("ok"):
        detail = opencode.get("error") or "接続できません"
        note = f"opencode に繋がりません（{detail}）"
    else:
        note = f"opencode {opencode.get('version') or '?'}"
    head = f"baton {result.get('version') or '?'} {result.get('url')}"
    if status == "stale":
        return (f"baton 版ずれ 実行中 {result.get('version') or '?'}"
                f" / リポジトリ {result.get('expected') or '?'}（{note}）")
    return f"baton 正常 {head}（{note}）"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="baton の稼働確認")
    parser.add_argument("--url", help="確認先（既定: 設定の host/port から作る）")
    parser.add_argument("--config", help="baton.json のパス（既定: XDG の baton.json）")
    parser.add_argument("--timeout", type=float, default=5.0, help="待ち時間（秒、既定 5）")
    parser.add_argument("--json", action="store_true", help="結果を JSON で出す")
    parser.add_argument("--expected", help="期待する版（既定: このリポジトリの VERSION）")
    parser.add_argument("--strict", action="store_true",
                        help="opencode に繋がらないときも失敗にする")
    args = parser.parse_args(argv)

    config_path = Path(args.config) if args.config else default_config_path()
    url = args.url
    if not url:
        host, port = config_host_port(config_path)
        url = f"http://{host}:{port}/health"

    expected = args.expected if args.expected is not None else repo_version()
    code, result = check(url, expected, args.timeout)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(describe(result))
    if (args.strict and result.get("status") == "ok"
            and not (result.get("opencode") or {}).get("ok")):
        code = 1
    return code


def default_config_path() -> Path:
    """XDG（無ければ ~/.config）の baton.json。"""
    base = Path.home() / ".config"
    import os

    value = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if value:
        base = Path(value)
    return base / "baton" / "baton.json"


if __name__ == "__main__":
    sys.exit(main())
