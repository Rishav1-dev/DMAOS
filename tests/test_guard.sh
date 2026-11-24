#!/bin/sh
# Shows what `board guard-commit` answers in each situation. It only runs guard-commit: no commit is ever made.
# Files are staged in a throwaway repo under /tmp; the real repository is only asked, never changed.
#   sh DMAOS-staging/DMAOS/tests/test_guard.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
B="python3 $HERE/../board.py"
T=/tmp/board-guard-tests
rm -rf $T; mkdir -p $T/repo $T/out
export BOARD_DB=$T/g.db BOARD_OUT=$T/out BOARD_ROOT=$T/repo BOARD_CONTAINER_LOG=$T/log.txt BOARD_ENFORCE=1
run() { label=$1; shift; out=$("$@" 2>&1); code=$?; echo "--- $label"; [ -n "$out" ] && echo "$out" | head -3 | cut -c1-210; echo "    exit code: $code"; }

cd $T/repo && git init -q && printf 'x\n' > m.txt && printf 'y\n' > other.txt
run "nothing staged" $B guard-commit
git add m.txt
run "m.txt staged, nobody holds the git lock" $B guard-commit
$B add "Module M" --files m.txt --as owner >/dev/null
$B claim T1 --as A1 >/dev/null; printf 'x2\n' >> m.txt
$B submit T1 --as A1 --how "cat m.txt" --result "m" >/dev/null
$B lock git --as A1 >/dev/null
run "A1 holds the lock but has no passed module" $B guard-commit
$B unlock git --as A1 >/dev/null
$B test --as A2 >/dev/null; $B pass T1 --as A2 >/dev/null; $B lock git --as A2 >/dev/null
run "A2 holds the lock and passed T1; only m.txt staged" $B guard-commit
git add other.txt
run "A2 holds the lock, but other.txt is staged too" $B guard-commit
git rm -q --cached other.txt
$B unlock git --as A2 >/dev/null; $B lock git --as owner >/dev/null
git add other.txt
run "the owner holds the lock (label-based until the identity step)" $B guard-commit
BOARD_ENFORCE=0 run "enforcement switched off (the owner's own PC)" $B guard-commit
echo
echo "No commit was made. Staged files in the throwaway repo: $(git diff --cached --name-only | tr '\n' ' ')"
