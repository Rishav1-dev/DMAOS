#!/bin/sh
# Tests for the usage log (characters printed and typed, per command, task and agent).
#   sh DMAOS-staging/DMAOS/tests/test_usage.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
B="python3 $HERE/../board.py"
T=/tmp/board-usage-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }

rm -rf $T; mkdir -p $T/proj/lib $T/out
export BOARD_DB=$T/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
printf 'x\n' > $T/proj/lib/a.py

$B add "Module A" --files lib/a.py --as owner >/dev/null
$B status --as A1 >/dev/null
$B claim T1 --as A1 >/dev/null
$B claim T9 --as A1 >/dev/null 2>&1   # refused on purpose: must be counted as refused

out=$($B usage)
ok "report lists the commands agents ran" "$out" "^  status "
ok "report lists the tasks" "$out" "^  T1 "
ok "report lists the agents" "$out" "^  A1 "
ok "refused commands are counted" "$out" "refused 1"
no "the owner's commands are left out by default" "$out" "^  add "
ok "the owner's commands can be included" "$($B usage --all)" "^  add "
ok "filter by task" "$($B usage --task T1)" "^  T1 "
ok "json output" "$($B usage --json)" '"total"'

# the numbers are real: out_chars of one status call equals what status printed
$B status --as A2 >/dev/null
printed=$($B status --as A2 | wc -c)
logged=$(python3 -c "
import sqlite3
c = sqlite3.connect('$T/b.db')
print(c.execute(\"SELECT out_chars FROM usage WHERE cmd='status' AND agent='A2' ORDER BY id DESC LIMIT 1\").fetchone()[0])")
ok "logged characters equal printed characters" "$logged" "^$printed\$"

before=$($B usage --json | python3 -c "import json,sys; print(json.load(sys.stdin)['total']['n'])")
BOARD_USAGE=0 $B status --as A1 >/dev/null
after=$($B usage --json | python3 -c "import json,sys; print(json.load(sys.stdin)['total']['n'])")
ok "BOARD_USAGE=0 switches the log off" "$after" "^$before\$"

python3 -c "
import sqlite3
c = sqlite3.connect('$T/b.db'); c.execute('DROP TABLE usage'); c.commit()"
out=$($B status --as A1 2>&1)
ok "a broken log never breaks a command" "$out" "BOARD"
ok "the log table comes back by itself" "$($B usage 2>&1)" "No usage logged yet\|USAGE"

echo
echo "FAILED CHECKS: $FAILS"
[ "$FAILS" -eq 0 ]
