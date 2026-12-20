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
import datetime
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8788
UNIT = "baton"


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401 - urllib の作法
        return None


def _base_url(url: str) -> str:
    return url[:-len("/health")] if url.endswith("/health") else url.rstrip("/")


def config_oidc(config_path: Path) -> bool:
    """設定で OIDC ログインが有効か。"""
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(cfg, dict) and cfg.get("oidc"))


def config_oidc_issuer(config_path: Path) -> str:
    """設定の oidc.issuer（無ければ空文字）。"""
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    oidc = cfg.get("oidc") if isinstance(cfg, dict) else None
    if not isinstance(oidc, dict):
        return ""
    return str(oidc.get("issuer") or "").rstrip("/")


def check_idp(issuer: str, timeout: float) -> dict[str, Any]:
    """IdP（Keycloak 等）の実体が生きているか well-known で確かめる。

    baton 側は /auth/login の 302 だけで IdP の死を検知できない
    （2026-12-19 の Keycloak 全停止で確認済み）ため、issuer 直接の疎通を見る。
    """
    well_known = issuer + "/.well-known/openid-configuration"
    result: dict[str, Any] = {"ok": False, "error": "", "url": well_known}
    try:
        request = urllib.request.Request(well_known,
                                         headers={"User-Agent": "baton-health"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            meta = json.loads(response.read())
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        result["error"] = f"IdP の well-known を読めません: {reason}"
        return result
    got = str((meta or {}).get("issuer") or "").rstrip("/") if isinstance(meta, dict) else ""
    if got != issuer:
        result["error"] = f"IdP の issuer が設定と違います（設定 {issuer} / 実際 {got or '?'}）"
        return result
    result["ok"] = True
    return result


def check_oidc(url: str, expected: bool, timeout: float = 5.0,
               issuer: str = "") -> dict[str, Any]:
    """OIDC の設定と /auth/login のリダイレクトを確認する。

    - `/auth/status` の oidc が設定と一致するか
    - 有効なら IdP の well-known が設定の issuer で応答するか
    - 有効なら `/auth/login` が IdP へ 302 するか（署名済み state 付き）
    """
    base = _base_url(url)
    result: dict[str, Any] = {"configured": expected, "enabled": False, "ok": False,
                              "error": "", "login": "", "idp": None}
    try:
        request = urllib.request.Request(base + "/auth/status",
                                         headers={"User-Agent": "baton-health"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = json.loads(response.read())
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        result["error"] = f"/auth/status を読めません: {reason}"
        return result
    result["enabled"] = bool(isinstance(status, dict) and status.get("oidc"))
    if result["enabled"] != expected:
        result["error"] = ("OIDC が設定されているのに無効です" if expected
                           else "OIDC が未設定なのに有効です")
        return result
    if not expected:
        result["ok"] = True
        return result

    if issuer:
        # IdP（Keycloak）実体の死は baton の 302 では見えないため直に確かめる。
        idp = check_idp(issuer, timeout)
        result["idp"] = idp
        if not idp.get("ok"):
            result["error"] = idp.get("error") or "IdP に届きません"
            return result

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(base + "/auth/login",
                                                headers={"User-Agent": "baton-health"}),
                         timeout=timeout) as response:
            code = response.status
            location = response.headers.get("Location") or ""
    except urllib.error.HTTPError as error:
        code = error.code
        location = error.headers.get("Location") or ""
    except (urllib.error.URLError, OSError) as error:
        reason = getattr(error, "reason", error)
        result["error"] = f"/auth/login に失敗: {reason}"
        return result
    result["login"] = location
    if not (300 <= code < 400) or not location.startswith(("http://", "https://")):
        result["error"] = f"/auth/login が IdP へリダイレクトしません（{code}）"
        return result
    if "client_id=" not in location or "redirect_uri=" not in location:
        result["error"] = "/auth/login のリダイレクトに client_id / redirect_uri がありません"
        return result
    result["ok"] = True
    return result


def _parse_last_check(value: Any, now: datetime.datetime) -> datetime.datetime | None:
    """update.lastCheck（"YYYY-MM-DDTHH:MM"、ローカル時刻）を aware な datetime にする。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    if now.tzinfo is not None:
        return parsed.replace(tzinfo=now.tzinfo)
    return parsed


def should_restart(update: Any, running: str, expected: str,
                   now: datetime.datetime | None = None) -> tuple[bool, str]:
    """自動更新が止まって版ずれが解けないとき、再起動すべきか判定する。

    - `auto` が有効で、リポジトリの版と実行中の版が違う
    - かつ lastCheck がチェック間隔より長く止まっている（チェックループが生きていない）

    版ずれでも lastCheck が新しければ、次のチェックを待つ（60 分間隔の通常の遅れ）。
    """
    if not isinstance(update, dict) or not update.get("auto"):
        return False, "自動更新が無効"
    if not expected:
        return False, "期待する版が分からない"
    if running == expected:
        return False, "最新"
    try:
        minutes = max(20, int(update.get("intervalMinutes") or 60) + 15)
    except (TypeError, ValueError):
        minutes = 75
    now = now or datetime.datetime.now().astimezone()
    last = _parse_last_check(update.get("lastCheck"), now)
    if last is None:
        return True, "最終チェック時刻が読めない"
    elapsed = (now - last).total_seconds() / 60
    if elapsed > minutes:
        return True, f"最終チェックから {elapsed:.0f} 分経過（閾値 {minutes} 分）"
    return False, f"次のチェック待ち（最終チェック {elapsed:.0f} 分前）"


def restart_service(unit: str = UNIT) -> tuple[bool, str]:
    """このユーザーの systemd で baton が動いているときだけ再起動する。"""
    try:
        probe = subprocess.run(["systemctl", "--user", "is-active", unit],
                               capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"systemctl を確認できません: {error}"
    if probe.returncode != 0 or probe.stdout.strip() != b"active":
        return False, "この環境では baton が動いていないため再起動しない"
    try:
        result = subprocess.run(["systemctl", "--user", "restart", unit],
                                capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"再起動に失敗: {error}"
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()[:200]
        return False, f"再起動に失敗: {detail}"
    return True, "再起動しました"


def check(url: str, expected: str, timeout: float = 5.0,
          oidc_expected: bool | None = None,
          oidc_issuer: str = "") -> tuple[int, dict[str, Any]]:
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
                     "version": opencode.get("version") or "",
                     "sleeping": bool(opencode.get("sleeping"))},
        "update": data.get("update") if isinstance(data.get("update"), dict) else {},
    }
    if expected and running and running != expected:
        result["status"] = "stale"
        # 版ずれでも早期 return しない。凍結中に OIDC が壊れても見逃さないため。
    if oidc_expected is not None:
        oidc = check_oidc(url, oidc_expected, timeout, issuer=oidc_issuer)
        result["oidc"] = oidc
        if not oidc.get("ok"):
            result["status"] = "oidc-broken"
            return 1, result
    if result["status"] == "stale":
        return 2, result
    return 0, result


def describe(result: dict[str, Any]) -> str:
    """1行の説明。ログでも目視でも読める形にする。"""
    status = result.get("status")
    if status == "down":
        return f"baton 応答なし {result.get('url')}: {result.get('error')}"
    if status == "oidc-broken":
        oidc = result.get("oidc") or {}
        return (f"baton OIDC 異常 {result.get('url')}"
                f"（{oidc.get('error') or 'ログインを確認できません'}）")
    opencode = result.get("opencode") or {}
    if not opencode.get("ok"):
        detail = opencode.get("error") or "接続できません"
        note = f"opencode に繋がりません（{detail}）"
    elif opencode.get("sleeping"):
        # コールドスタートで止めている pod。異常ではない。
        note = "opencode 休止中（コールドスタート）"
    else:
        note = f"opencode {opencode.get('version') or '?'}"
    oidc = result.get("oidc")
    if isinstance(oidc, dict):
        note += "、OIDC " + ("有効" if oidc.get("enabled") else "無効")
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
    parser.add_argument("--no-restart", action="store_true",
                        help="版ずれが解けないときの baton 自動再起動をしない")
    args = parser.parse_args(argv)

    config_path = Path(args.config) if args.config else default_config_path()
    url = args.url
    if not url:
        host, port = config_host_port(config_path)
        url = f"http://{host}:{port}/health"

    expected = args.expected if args.expected is not None else repo_version()
    oidc_expected = config_oidc(config_path)
    oidc_issuer = config_oidc_issuer(config_path) if oidc_expected else ""
    code, result = check(url, expected, args.timeout,
                         oidc_expected=oidc_expected, oidc_issuer=oidc_issuer)

    # 自動更新が止まって版ずれが解けない（lastCheck が間隔より古い）ときは
    # このホストの baton を再起動して回収する。タイマーから同じホストで動く前提。
    update = result.get("update") if isinstance(result.get("update"), dict) else {}
    running = str(result.get("version") or "")
    want_restart = not args.no_restart and bool(running) and should_restart(
        update, running, expected)[0]
    restarted = False
    if want_restart:
        restarted, message = restart_service()
        if restarted:
            print(f"baton-health: 版ずれが解けないため baton を{message}"
                  f"（{should_restart(update, running, expected)[1]}）")
            code = 2
        else:
            print(f"baton-health: 自動再起動しない（{message}）", file=sys.stderr)

    if args.json:
        result["restarted"] = restarted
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
