#!/bin/sh
# Tests for the dashboard's Diffs data (board_web.py): each task shows only its own files, and changes no task
# declared are listed apart. Throwaway board under /tmp.
#   sh DMAOS-staging/DMAOS/tests/test_web.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-web-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_HARDENED BOARD_PEER_USER BOARD_PRESENTED_ID BOARD_RUNNER BOARD_AUTO_NEXT
rm -rf $T; mkdir -p $T/proj/m $T/out $T/db
export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
# J FILE 'python expression on d'   (d = the JSON object in a dashboard data file)
J() { python3 -c "import json, sys; s = open(sys.argv[1]).read(); d = json.loads(s[s.index('] = ') + 4:].rstrip().rstrip(';'))
print($2)" "$T/out/dashboard/data/$1" 2>&1; }

$B setting phase work --as owner >/dev/null
$B module add M --paths m/ --as owner >/dev/null
$B add "one" --files m/a.py --module M --as owner >/dev/null
$B add "two" --files m/b.py --module M --as owner >/dev/null
$B claim TM1 --as A1 >/dev/null
$B claim TM2 --as A2 >/dev/null
sleep 1
printf 'a = 1\n' > $T/proj/m/a.py
printf 'b = 2\n' > $T/proj/m/b.py
printf 'stray = 3\n' > $T/proj/m/stray.py
BOARD_AUTO_NEXT=0 $B submit TM1 --how x --result y --as A1 >/dev/null
BOARD_AUTO_NEXT=0 $B submit TM2 --how x --result y --as A2 >/dev/null
$B status --as owner >/dev/null  # any command rewrites the dashboard data

echo "== each task shows only its own files"
ok "TM1 lists its own file" "$(J diffs.js "[f['path'] for t in d['tasks'] if t['id']=='TM1' for f in t['files']]")" "^\['m/a.py'\]$"
ok "TM2 lists its own file" "$(J diffs.js "[f['path'] for t in d['tasks'] if t['id']=='TM2' for f in t['files']]")" "^\['m/b.py'\]$"
no "no task lists an undeclared file" "$(J diffs.js "[f['kind'] for t in d['tasks'] for f in t['files']]")" "undeclared"
ok "another task's file is not stored as undeclared" "$(python3 -c "import sqlite3; print(sqlite3.connect('$T/db/b.db').execute(\"select count(*) from diffs where kind='undeclared' and path in ('m/a.py','m/b.py')\").fetchone()[0])")" "^0$"
ok "a file no task declared is listed apart" "$(J diffs.js "[o['path'] for o in d['outside']]")" "^\['m/stray.py'\]$"
ok "... with the tasks that were open when it changed" "$(J diffs.js "d['outside'][0]['while']")" "TM1"

echo "== the dashboard names the active project (project switching)"
BOARD_PROJECT_NAME=scrap $B status --as owner >/dev/null
ok "the data names the project" "$(J state.js "d.get('project')")" "^scrap$"
$B status --as owner >/dev/null
ok "without projects there is no name" "$(J state.js "d.get('project')")" "^None$"
ok "the page shows DMAOS: NAME" "$(cat $SRC/dashboard/app.js)" "DMAOS: "

echo "== owner notifications (the dashboard tab sends them)"
ok "the page has the notify button" "$(cat $SRC/dashboard/index.html)" 'id="notify"'
ok "the page uses L.notices" "$(cat $SRC/dashboard/app.js)" "L.notices("
ok "notifications only when not looking" "$(cat $SRC/dashboard/app.js)" "document.hidden"
ok "the choice is remembered" "$(cat $SRC/dashboard/app.js)" "dmaosNotify"
ok "a project switch starts fresh (no popups for the other project's events)" "$(cat $SRC/dashboard/app.js)" "s.project !== lastProject"

echo
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
