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

cat <<EOF
installed:
  $bin_dir/baton
  $bin_dir/pymysql/
  $config_dir/baton.json
  $config_dir/shortcuts.json
  $unit_dir/baton.service
  $unit_dir/baton-health.service
  $unit_dir/baton-health.timer

next:
  systemctl --user daemon-reload
  systemctl --user enable --now baton
  systemctl --user enable --now baton-health.timer
  journalctl --user -u baton -f
  python3 $repo/scripts/health.py
EOF
