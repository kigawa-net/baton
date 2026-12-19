#!/bin/sh
# テストをバッチに分けて実行する。ホストが高負荷のときは unittest discover の
# 全体一括が SIGTERM で落ちることがあるため、パターンで分けて起動し直す。
# （バッチを分けると 1 プロセスの import 量が減り、落ちにくい。2026-12-18 実測）
# 使い方: scripts/run-tests.sh [-v]  （CI は従来どおり discover 一括を使う）
set -e
cd "$(dirname "$0")/.."
verbose=""
[ "${1:-}" = "-v" ] && verbose="-v"
total=0
for pat in 'test_[a-f]*.py' 'test_[g-m]*.py' 'test_[n-p]*.py' 'test_[q-s]*.py' 'test_[t-z]*.py'; do
    python3 -u -m unittest discover -s tests -p "$pat" $verbose
    echo "chunk $pat OK"
done
echo "all chunks OK"
