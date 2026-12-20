#!/bin/sh
# テストをバッチに分けて実行する。ホストが高負荷のときは unittest discover の
# 全体一括が SIGTERM で落ちることがあるため、パターンで分けて起動し直す。
# （バッチを分けると 1 プロセスの import 量が減り、落ちにくい。2026-12-18 実測）
# 使い方: scripts/run-tests.sh [-v]  （CI は従来どおり discover 一括を使う）
set -e
cd "$(dirname "$0")/.."
verbose=""
[ "${1:-}" = "-v" ] && verbose="-v"
# SKIP="test_coder.py test_x.py" のように書くと、そのファイルを一時的に外して
# 回す（並行セッションが実装中のテストが set -e で最初のバッチを止めると、
# 自分のテストも実行されないため）。終了時に必ず元へ戻す。
skip="${SKIP:-}"
restore_skip() {
    [ -z "$skip" ] && return 0
    for f in $skip; do
        [ -f "tests/$f.skip" ] && mv "tests/$f.skip" "tests/$f"
    done
}
if [ -n "$skip" ]; then
    for f in $skip; do
        [ -f "tests/$f" ] && mv "tests/$f" "tests/$f.skip"
    done
    trap restore_skip EXIT
fi
total=0
for pat in 'test_[a-f]*.py' 'test_[g-m]*.py' 'test_[n-p]*.py' 'test_[q-s]*.py' 'test_[t-z]*.py'; do
    python3 -u -m unittest discover -s tests -p "$pat" $verbose
    echo "chunk $pat OK"
done
restore_skip
trap - EXIT
echo "all chunks OK"
