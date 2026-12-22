#!/bin/sh
# Tests for enforced identity: verified who(), sub-agent families, and the root service end to end.
# Throwaway databases and folders under /tmp only. Creates no users and never runs setup.sh.
# The service part needs root and the standard `nobody` user (it plays the agent); it is skipped otherwise.
#   sh tests/test_r6.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-r6-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_OWNER_ID
fresh() {
  rm -rf $T; mkdir -p $T/proj/lib/m1 $T/out $T/db $T/ids
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  printf 'def a():\n    return 1\n' > $T/proj/lib/a.py
  printf 'x = 1\n' > $T/proj/lib/m1/x.py
}
owner_cred() { sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}'; }
# hh OSUSER ID args...: the board as the root service would start it
hh() { u=$1; i=$2; shift 2; env BOARD_HARDENED=1 BOARD_PEER_USER="$u" BOARD_PRESENTED_ID="$i" $B "$@" 2>&1; }

if [ "$(id -u)" != 0 ]; then echo "SKIP: board admin needs root"; exit 0; fi

echo "== verified identity (the environment the root service sets; agents cannot set it)"
fresh
OWN=$($B admin init | owner_cred)
$B admin enroll A1 --user agent1 --file $T/ids/a1.id >/dev/null
$B admin enroll A2 --user agent2 --file $T/ids/a2.id >/dev/null
I1=$(cat $T/ids/a1.id); I2=$(cat $T/ids/a2.id)
ok "the owner credential was shown once at init" "$OWN" "^[A-Za-z0-9]\{18\}O9$"
ok "right ID from the right OS user: verified, no --as typed" "$(hh agent1 "$I1" whoami)" "^A1 .*Verified"
ok "agent2 with its own ID is A2" "$(hh agent2 "$I2" whoami)" "^A2 "
ok "A1's ID from agent2 is refused" "$(hh agent2 "$I1" whoami)" "REFUSED: identity check failed (ID presented from the wrong OS user)"
ok "no ID on file: not enrolled" "$(hh agent3 "" whoami)" "REFUSED: OS user agent3 is not enrolled"
ok "a malformed ID is refused" "$(hh agent1 "short" whoami)" "malformed ID"
ok "A1 cannot act as A2" "$(hh agent1 "$I1" whoami --as A2)" "REFUSED: you are A1"
ok "A1 cannot act as the owner" "$(hh agent1 "$I1" whoami --as owner)" "REFUSED: you are A1"
ok "a sub-agent label of A1 is allowed" "$(hh agent1 "$I1" whoami --as A1.1)" "^A1.1 "
ok "a made-up label starting with A1 is refused" "$(hh agent1 "$I1" whoami --as A1x)" "REFUSED: you are A1"
ok "the owner credential from an agent user is refused" "$(hh agent1 "$OWN" whoami)" "REFUSED: identity check failed"
ok "root without --as: read-only, no identity" "$(hh root "" whoami)" "No identity"
ok "root with the owner credential is the owner" "$(hh root "$OWN" whoami --as owner)" "^owner"
ok "root --as owner without the credential is refused" "$(hh root "" whoami --as owner)" "need the owner credential"
ok "root with an agent's ID is not the owner" "$(hh root "$I1" whoami --as owner)" "owner credential not accepted"
ok "root cannot act as an agent" "$(hh root "$OWN" whoami --as A1)" "root acts only as the owner"
ok "without the service's peer user nothing works" "$(hh "" "$I1" whoami)" "did not say who is calling"
ok "agent hints carry no --as" "$(hh agent1 "$I1" status)" "."
no "agent hints carry no --as (checked)" "$(hh agent1 "$I1" status)" "--as A1"
out=$($B admin failures)
ok "failed checks are logged" "$out" "wrong OS user"
no "the log never holds an ID" "$out" "$I1"
ok "three failures from one OS user raise a flag" "$(python3 -c "
import sqlite3; print(sqlite3.connect('$T/db/b.db').execute(\"select count(*) from events where kind='auth_flag'\").fetchone()[0])")" "^[1-9]"
out=$(BOARD_ID_DIR=$T/store $B admin regen A1)
ok "regen with the root-only store writes <osuser>.id there" "$out" "$T/store/agent1.id (readable only by root"
ok "the stored ID file is mode 600" "$(stat -c %a $T/store/agent1.id)" "^600$"
ok "the old ID stopped working" "$(hh agent1 "$I1" whoami)" "REFUSED"
ok "the new ID works" "$(hh agent1 "$(cat $T/store/agent1.id)" whoami)" "^A1 "

echo "== families: a family never reviews its own work unless only one family exists"
fresh
$B add "Task one" --files lib/a.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
BOARD_AUTO_NEXT=0 $B submit T1 --how "read it" --result "done" --as A1 >/dev/null
out=$($B test T1 --as A1.1)
ok "solo: a sibling may review, with a warning" "$out" "WARNING: A1.1 reviews T1 by A1, its own family"
ok "solo: the sibling review starts" "$out" "TESTING T1"
fresh
$B status --as A2 >/dev/null
$B add "Task one" --files lib/a.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
BOARD_AUTO_NEXT=0 $B submit T1 --how "read it" --result "done" --as A1 >/dev/null
ok "two families: A1.1 cannot test A1's task" "$($B test T1 --as A1.1)" "your own family"
ok "two families: nothing is offered to A1.1" "$($B test --as A1.1)" "nothing is waiting"
ok "two families: A2 tests it" "$($B test T1 --as A2)" "TESTING T1"
fresh
$B status --as A2 >/dev/null
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B add "Mod task" --files lib/m1/x.py --module M1 --as owner >/dev/null 2>&1 || $B add "Mod task" --files lib/m1/x.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
BOARD_AUTO_NEXT=0 $B submit T1 --how "read it" --result "done" --as A1 >/dev/null
ok "two families: A1.2 cannot review module M1 of A1" "$($B test M1 --as A1.2)" "family"

echo "== the root service end to end (nobody plays an agent)"
if ! id nobody >/dev/null 2>&1 || ! command -v runuser >/dev/null; then
  echo "SKIP: needs the nobody user and runuser"
else
  S=/tmp/board-r6-svc
  rm -rf $S; mkdir -p $S/proj $S/db $S/ids $S/run $S/runner $S/out
  chmod 0755 $S $S/proj $S/run $S/out; chmod 0700 $S/ids $S/runner $S/db
  NG=$(id -gn nobody)
  cat > $S/board.env <<EOF
PROJECT=$S/proj
CODE=$SRC
BOARD_DB=$S/db/b.db
BOARD_OUT=$S/out
ID_DIR=$S/ids
RUN_DIR=$S/run
RUNNER_DIR=$S/runner
LOG=$S/boardd.log
MELTDOWN=off
SERVICE_USER=root
SANDBOX_USER=nobody
PROJECT_GROUP=root
USERS_GROUP=$NG
ALLOWED_USERS=nobody
ACTIVE_FILE=$S/no-active-project
PROJECTS_CONF=$S/no-projects
SWITCH_NOTICE=$S/no-notice.json
EOF
  export DMAOS_CONF=$S/board.env
  SOWN=$(BOARD_DB=$S/db/b.db BOARD_OUT=$S/out BOARD_ROOT=$S/proj BOARD_ID_DIR=$S/ids $B admin init --agents nobody:A1 | owner_cred)
  ok "init wrote the agent's ID to the root-only store" "$(ls $S/ids)" "nobody.id"
  SID=$(cat $S/ids/nobody.id)
  python3 $SRC/setup/boardd.py & DPID=$!
  i=0; while [ $i -lt 30 ] && [ ! -S $S/run/board.sock ]; do sleep 0.2; i=$((i+1)); done
  C="python3 $SRC/setup/board_client.py"
  AS() { runuser -u nobody -- env DMAOS_CONF=$S/board.env $C "$@" 2>&1; }
  ok "the agent types plain board whoami and is verified as A1" "$(AS whoami)" "^A1 .*Verified"
  ok "the agent cannot read its own ID" "$(runuser -u nobody -- cat $S/ids/nobody.id 2>&1)" "Permission denied"
  ok "the agent cannot act as the owner" "$(AS whoami --as owner)" "REFUSED"
  AS whoami --as A2 >/dev/null; ok "refusals reach the client as exit code 1" "$?" "^1$"
  out=$(runuser -u nobody -- python3 -c "
import json, socket, struct
s = socket.socket(socket.AF_UNIX); s.connect('$S/run/board.sock')
s.sendall((json.dumps({'argv': ['whoami', '--as', 'owner'], 'id': '$SOWN'}) + '\n').encode())
print(s.recv(4096)[5:].decode())")
  ok "an ID an agent puts in the request is ignored (the owner credential does not work from an agent)" "$out" "REFUSED"
  ok "root through the service with the owner credential is the owner" "$(BOARD_OWNER_ID=$SOWN $C whoami --as owner)" "^owner"
  ok "root without --as gets the read-only view" "$($C status)" "."
  RUN="import sys; sys.path.insert(0, '$SRC'); import board_checks; print(board_checks.sandbox_run(sys.argv[1:], float('3')))"
  ok "checks run as the sandbox user (nobody here)" "$(BOARD_RUNNER=$S/runner/runner.sock python3 -c "$RUN" id -un)" "(0, 'nobody"
  ok "a check that runs too long is stopped" "$(BOARD_RUNNER=$S/runner/runner.sock python3 -c "$RUN" sleep 10)" "(124, 'timed out"
  ok "a check sees a clean environment (no ID)" "$(BOARD_RUNNER=$S/runner/runner.sock BOARD_PRESENTED_ID=x python3 -c "$RUN" env)" "CI=1"
  no "a check sees a clean environment (checked)" "$(BOARD_RUNNER=$S/runner/runner.sock BOARD_PRESENTED_ID=x python3 -c "$RUN" env)" "BOARD_"
  # 2026-12-17 (prompt-injection gap 1): checks run agent-written code; it cannot send anything out
  ok "a check cannot open an internet socket" "$(BOARD_RUNNER=$S/runner/runner.sock python3 -c "$RUN" python3 -c 'import socket; socket.socket(socket.AF_INET)')" "PermissionError"
  ok "... a check can still use local Unix sockets" "$(BOARD_RUNNER=$S/runner/runner.sock python3 -c "$RUN" python3 -c 'import socket; socket.socket(socket.AF_UNIX); print(6*7)')" "(0, '42"
  ok "an agent cannot reach the runner" "$(runuser -u nobody -- env BOARD_RUNNER=$S/runner/runner.sock python3 -c "$RUN" id)" "(126, 'the sandbox runner is not reachable"
  no "the service log holds no ID" "$(cat $S/boardd.log)" "$SID"
  ok "the service log records user and command" "$(cat $S/boardd.log)" "board user=nobody cmd=whoami"
  kill $DPID 2>/dev/null; wait $DPID 2>/dev/null
  ok "after stop the client says the service is not running" "$(AS status)" "service is not running"
  unset DMAOS_CONF
fi

echo
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
