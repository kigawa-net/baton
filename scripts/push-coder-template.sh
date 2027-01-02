#!/usr/bin/env bash
# examples/coder/baton-workspace を Coder に登録する（.github/workflows/coder-template.yml から呼ぶ）。
#
# 版の名前は <テンプレートの tree の先頭12桁>-<時刻>。有効な版と同じ内容なら何もしない。
# 遅れて動いた古い CI が新しい版を巻き戻さないよう、登録の前と有効化の前の2回、
# main の最新と同じ内容かを確かめる。違えば新しい方の CI に任せて終わる。
#
# 環境変数: CODER_URL, CODER_SESSION_TOKEN（coder CLI が読む）, CODER_ORGANIZATION
set -euo pipefail

template=${CODER_TEMPLATE:-baton}
dir=examples/coder/baton-workspace
remote=${REMOTE:-origin}

if [ -z "${CODER_SESSION_TOKEN:-}" ]; then
  echo "CODER_TEMPLATE_TOKEN が未設定のため、登録しません。"
  exit 0
fi

tree=$(git rev-parse "HEAD:$dir")
is_latest() {
  git fetch -q --depth=1 "$remote" main
  [ "$(git rev-parse "FETCH_HEAD:$dir")" = "$tree" ]
}
active_name() {
  local rows
  rows=$(coder templates versions list "$template" -o json) || return 1
  python3 -I -c '
import json, sys
names = [r["TemplateVersion"]["name"] for r in json.load(sys.stdin) if r["active"]]
if len(names) != 1:
    sys.exit("有効な版を確認できません")
print(names[0])' <<<"$rows"
}

if ! is_latest; then
  echo "main に新しいテンプレートがあるため、この版は登録しません。"
  exit 0
fi
before=$(active_name)
if [ "${before%%-*}" = "${tree:0:12}" ]; then
  echo "登録済みです: $before"
  exit 0
fi

name="${tree:0:12}-$(date +%s)"
coder templates push "$template" --directory "$dir" --name "$name" \
  --message "main $(git rev-parse --short=12 HEAD)" --activate=false -y

if ! is_latest; then
  echo "登録中に main が進んだため、$name は有効にしません。"
  exit 0
fi
coder templates versions promote --template "$template" --template-version "$name"
after=$(active_name)
if [ "$after" != "$name" ]; then
  echo "有効な版が $name になっていません: $after" >&2
  exit 1
fi
echo "登録しました: $before -> $name"
