#!/usr/bin/env bash
# Install the baton binary, example configuration, and systemd unit.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
bin_dir="${XDG_BIN_HOME:-$HOME/.local/bin}"
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/baton"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

mkdir -p "$bin_dir" "$config_dir" "$unit_dir"

install -m 0755 "$repo/baton" "$bin_dir/baton"

# MariaDB 用のクライアント（同梱の pymysql）も実行ディレクトリへ置く。
rm -rf "$bin_dir/pymysql"
cp -r "$repo/pymysql" "$bin_dir/pymysql"

install -m 0644 "$repo/systemd/baton.service" "$unit_dir/baton.service"

# Discord 橋渡し（任意）。本体と単位ファイルを置き、discord.py の venv は
# uv があれば作る（無ければ README「Discord 連携」の手順に従う）。
install -m 0755 "$repo/baton-discord-bridge" "$bin_dir/baton-discord-bridge"
install -m 0644 "$repo/systemd/baton-discord-bridge.service" \
  "$unit_dir/baton-discord-bridge.service"
if [ ! -f "$config_dir/discord-bridge.json" ]; then
  cp "$repo/examples/discord-bridge.json" "$config_dir/discord-bridge.json"
fi
bridge_venv="${XDG_DATA_HOME:-$HOME/.local/share}/baton/discord-bridge"
if [ ! -x "$bridge_venv/bin/python" ] && command -v uv >/dev/null 2>&1; then
  uv venv "$bridge_venv" >/dev/null &&
    uv pip install --python "$bridge_venv/bin/python" discord.py >/dev/null ||
    echo "discord.py の導入に失敗しました（README「Discord 連携」の手順で入れてください）"
fi

# 稼働確認（/health と版の比較）。リポジトリの位置を焼き込んで置く。
sed "s#@REPO@#$repo#g" "$repo/systemd/baton-health.service" \
  > "$unit_dir/baton-health.service"
chmod 0644 "$unit_dir/baton-health.service"
install -m 0644 "$repo/systemd/baton-health.timer" "$unit_dir/baton-health.timer"

if [ ! -f "$config_dir/baton.json" ]; then
  if [ -f "$HOME/.config/opencode/promptd.json" ]; then
    cp "$HOME/.config/opencode/promptd.json" "$config_dir/baton.json"
    echo "migrated old promptd.json to $config_dir/baton.json"
  else
    cp "$repo/examples/baton.json" "$config_dir/baton.json"
  fi
fi

if [ ! -f "$config_dir/shortcuts.json" ]; then
  if [ -f "$HOME/.config/opencode/prompt-shortcuts.json" ]; then
    cp "$HOME/.config/opencode/prompt-shortcuts.json" "$config_dir/shortcuts.json"
    echo "migrated old prompt-shortcuts.json to $config_dir/shortcuts.json"
  else
    cp "$repo/examples/shortcuts.json" "$config_dir/shortcuts.json"
  fi
fi

# 待ち受けソケットを systemd に保持させる（socket activation）。
# 再起動・更新の間も接続が拒否されなくなる。baton.json の host / port を焼き込む。
listen=$(python3 - "$config_dir/baton.json" <<'PY'
import json, sys
host, port = "127.0.0.1", 8788
try:
    with open(sys.argv[1]) as f:
        data = json.load(f)
    host = str(data.get("host") or host)
    port = int(data.get("port") or port)
except Exception:
    pass
if host in ("", "*", "0.0.0.0", "::"):
    print(port)
elif ":" in host:
    print("[%s]:%d" % (host, port))
else:
    print("%s:%d" % (host, port))
PY
)
sed "s#@LISTEN@#$listen#g" "$repo/systemd/baton.socket" > "$unit_dir/baton.socket"
chmod 0644 "$unit_dir/baton.socket"

cat <<EOF
installed:
  $bin_dir/baton
  $bin_dir/pymysql/
  $bin_dir/baton-discord-bridge
  $config_dir/baton.json
  $config_dir/shortcuts.json
  $config_dir/discord-bridge.json
  $unit_dir/baton.service
  $unit_dir/baton.socket
  $unit_dir/baton-discord-bridge.service
  $unit_dir/baton-health.service
  $unit_dir/baton-health.timer

next:
  systemctl --user daemon-reload
  systemctl --user enable --now baton.socket
  systemctl --user enable --now baton
  systemctl --user enable --now baton-health.timer
  journalctl --user -u baton -f
  python3 $repo/scripts/health.py
EOF
