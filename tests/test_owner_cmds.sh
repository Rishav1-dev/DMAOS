#!/bin/sh
# Tests for the owner commands: board help --owner|--agent, the client's root commands (agent, service, update,
# check-walls) and the --owner flag. Throwaway boards and a fake setup.sh: nothing real is installed or restarted.
#   sh DMAOS-staging/DMAOS/tests/test_owner_cmds.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-owner-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_OWNER_ID DMAOS_CONF
fresh() {
  rm -rf $T; mkdir -p $T/proj $T/out $T/db
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
}

echo "== help"
fresh
out=$($B help --owner)
ok "owner help: header" "$out" "^OWNER COMMANDS (root, Docker Desktop Exec tab"
ok "owner help: agent add" "$out" "board agent add agentN"
ok "owner help: update" "$out" "board update"
ok "owner help: service" "$out" "board service start|stop|restart"
ok "owner help: check-walls" "$out" "board check-walls"
ok "owner help: plan decisions" "$out" "board plan show|approve|reject|release"
out=$($B help --agent)
ok "agent help: header" "$out" "^AGENT COMMANDS (you never type an ID"
ok "agent help: wait" "$out" "board wait"
ok "agent help: plan submit" "$out" "board plan format|submit PATH"
missing=$(python3 -c "
import sys, io, contextlib; sys.path.insert(0, '$SRC'); sys.argv = ['board', 'help', '--agent']
import board; board.build_parser()
buf = io.StringIO()
import board_help
with contextlib.redirect_stdout(buf):
    board_help.cmd_help(None, type('A', (), {'for_owner': False, 'for_agent': True})(), None)
text = buf.getvalue()
print(' '.join(sorted(c for c in board.AGENT_CMDS if 'board ' + c not in text)) or 'none')" 2>&1)
ok "agent help names every agent command" "$missing" "^none$"
ok "plain help points to both lists" "$($B help)" "board help --owner   commands for the owner"
ok "... and the agent list" "$($B help)" "board help --agent   commands for agents"
ok "both flags also point to both lists" "$($B help --owner --agent)" "board help --agent   commands for agents"
no "help is allowed in the planning phase" "$($B help --agent --as A1)" "REFUSED"
ok "an owner command without the client is refused" "$($B agent list --as A1)" "owner command: run it as root in the Docker Desktop Exec tab"

echo "== client: the owner commands"
fresh
mkdir -p $T/code/setup $T/src/setup $T/code2/setup $T/run
for f in $SRC/*.py $SRC/board.config.json; do ln -s $f $T/code/; done
printf '#!/bin/sh\necho "SETUP $*"\n' > $T/code/setup/setup.sh
printf '#!/bin/sh\necho "SRCSETUP $*"\n' > $T/src/setup/setup.sh
printf '#!/bin/sh\necho "SETUP failed" >&2\nexit 4\n' > $T/code2/setup/setup.sh
conf() {  # conf FILE CODE [SRC]
  printf 'PROJECT=%s\nCODE=%s\nBOARD_DB=%s\nBOARD_OUT=%s\nID_DIR=%s\nRUN_DIR=%s\nRUNNER_DIR=%s\nLOG=%s\n' \
    $T/proj "$2" $T/db/b.db $T/out $T/ids $T/run $T/run $T/log > "$1"
  [ -n "${3:-}" ] && echo "SRC=$3" >> "$1"; chmod 644 "$1"; }
conf $T/board.env $T/code $T/src
conf $T/board2.env $T/code2 $T/src
conf $T/board3.env $T/code
chmod 755 $T $T/code $T/code/setup $T/src $T/src/setup
C() { DMAOS_CONF=$T/board.env python3 $SRC/setup/board_client.py "$@" 2>&1 </dev/null; }
$B status --as owner >/dev/null 2>&1
ok "agent add shows the plan" "$(C agent add agent3)" "^SETUP add-agent agent3$"
ok "agent add --yes does it" "$(C agent add agent3 --yes)" "^SETUP add-agent agent3 --yes$"
ok "a habitual --as owner is ignored" "$(C agent add agent3 --as owner --yes)" "^SETUP add-agent agent3 --yes$"
ok "agent new-id" "$(C agent new-id A1 --yes)" "^SETUP regen A1 --yes$"
ok "service status" "$(C service status)" "^SETUP status$"
ok "service restart" "$(C service restart --yes)" "^SETUP restart --yes$"
ok "check-walls" "$(C check-walls)" "^SETUP verify$"
out=$(C update)
ok "update shows the diff (installed setup.sh)" "$out" "^SETUP update$"
no "... and restarts nothing" "$out" "SETUP restart"
out=$(C update --yes)
ok "update --yes installs (installed setup.sh)" "$out" "^SETUP update --yes$"
ok "... and restarts the service" "$out" "^SETUP restart --yes$"
DMAOS_CONF=$T/board2.env python3 $SRC/setup/board_client.py service status >/dev/null 2>&1
ok "setup.sh's exit code reaches the owner" "rc=$?" "^rc=4$"
ok "setup.sh's message reaches the owner" "$(DMAOS_CONF=$T/board2.env python3 $SRC/setup/board_client.py service status 2>&1)" "SETUP failed"
ok "agent list runs board admin list" "$(C agent list)" "^name       label"
ok "update without a recorded source folder says how to fix it" "$(DMAOS_CONF=$T/board3.env python3 $SRC/setup/board_client.py update 2>&1)" "board update needs the source folder"
ok "an unknown action points to the owner help" "$(C agent fly)" "board help --owner"
out=$(runuser -u nobody -- env DMAOS_CONF=$T/board.env python3 $SRC/setup/board_client.py agent add agent3 --yes 2>&1)
ok "not root: refused" "$out" "owner command: run it as root in the Docker Desktop Exec tab"
no "... and setup.sh never ran" "$out" "SETUP"
runuser -u nobody -- env DMAOS_CONF=$T/board.env python3 $SRC/setup/board_client.py service status >/dev/null 2>&1
ok "not root: exit code 1" "rc=$?" "^rc=1$"
before=$(md5sum /etc/dmaos/board.env 2>/dev/null)
sh $SRC/setup/setup.sh update >/dev/null 2>&1
ok "a dry-run setup.sh update leaves board.env alone" "$(md5sum /etc/dmaos/board.env 2>/dev/null)" "^$before$"
ok "setup.sh records SRC when it writes the config" "$(grep -c '^SRC=\$SRC$' $SRC/setup/setup.sh)" "^1$"
ok "setup.sh update --yes reinstalls the client" "$(sed -n '/^  update)/,/^    ;;/p' $SRC/setup/setup.sh | grep -c install_client)" "^1$"

echo "== --owner"
FL() { python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); import board_client as c; print(' '.join(c.owner_flag(sys.argv[1:])))" "$@"; }
ok "client: --owner on a decision means --as owner" "$(FL plan show --owner)" "^plan show --as owner$"
ok "client: --owner on an owner command means --yes" "$(FL agent add agent3 --owner)" "^agent add agent3 --yes$"
ok "client: --owner on admin means --yes" "$(FL admin reset-board --owner)" "^admin reset-board --yes$"
ok "client: help --owner is left alone" "$(FL help --owner)" "^help --owner$"
ok "client: root owner command with --owner" "$(C agent add agent3 --owner)" "^SETUP add-agent agent3 --yes$"
ok "client: service restart --owner" "$(C service restart --owner)" "^SETUP restart --yes$"
fresh
$B status --as A1 >/dev/null
mkdir -p $T/proj/src/auth
printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\n' > $T/proj/p.txt
out=$($B plan submit p.txt --as A1)
ok "the planner is told the owner's command with --owner" "$out" "^Tell the owner: board plan show --owner$"
out=$($B plan show --owner)
ok "plan show --owner works without the client" "$out" "^PLAN v1 from A1"
ok "the decision lines say --owner" "$out" "^To approve:                 board plan approve --owner$"
ok "... and the reject line" "$out" '^To reject:                  board plan reject --owner --reason "what is wrong"$'
ok "--as owner still works" "$($B plan approve --as owner)" "^PLAN v1 APPROVED"
ok "setting with --owner" "$($B setting cross_module on --owner)" "^cross_module = on$"
ok "module add with --owner" "$($B module add M9 --paths lib/ --owner)" "^module M9"
$B add "Idea" --files src/auth/idea.py --as A2 >/dev/null
ok "the owner footer says --owner" "$($B status --owner)" "^  To approve: board approve T[A-Z0-9]* --owner$"
ok "refusals for agents say --owner" "$($B setting phase work --as A2)" "the owner runs it with --owner"
$B admin init >/dev/null 2>&1
$B admin enroll A1 --user agent1 --file $T/a1.id >/dev/null
ok "hardened: an agent typing --owner is refused" "$(env BOARD_HARDENED=1 BOARD_PEER_USER=agent1 BOARD_PRESENTED_ID=$(cat $T/a1.id) $B whoami --owner 2>&1)" "REFUSED: you are A1"

echo "== review: board update never runs source-folder code as root"
fresh
mkdir -p $T/code/setup $T/src/setup $T/run
for f in $SRC/*.py $SRC/board.config.json; do ln -s $f $T/code/; done
printf '#!/bin/sh\necho "SETUP $* SRC=${SRC:-none}"\n' > $T/code/setup/setup.sh
printf '#!/bin/sh\necho "SRCSETUP ran as root"\n' > $T/src/setup/setup.sh
conf $T/board.env $T/code $T/src
out=$(C update)
no "board update does not run the source folder's setup.sh" "$out" "SRCSETUP"
ok "board update runs the installed setup.sh with the source folder" "$out" "^SETUP update SRC=$T/src$"
out=$(C update --yes)
ok "board update --yes: install, with the source folder" "$out" "^SETUP update --yes SRC=$T/src$"
ok "board update --yes: then restart" "$out" "^SETUP restart --yes SRC=none$"
rm -rf $T/src2; cp -r $SRC $T/src2 2>/dev/null; echo "# MARKER-FROM-SRC2" >> $T/src2/setup/board_client.py
out=$(SRC=$T/src2 sh $SRC/setup/setup.sh update 2>&1)
ok "setup.sh update copies the setup files from SRC, not from its own folder" "$out" "MARKER-FROM-SRC2"

echo "== service status: one clear line"
fresh
mkdir -p $T/code/setup $T/run
for f in $SRC/*.py $SRC/board.config.json; do ln -s $f $T/code/; done
printf '#!/bin/sh\necho "SETUP $*"\n' > $T/code/setup/setup.sh
conf $T/board.env $T/code $T/src
ok "client: service status --full is passed on" "$(C service status --full)" "^SETUP status --full$"
out=$(sh $SRC/setup/setup.sh status 2>&1)
ok "status starts with RUNNING or STOPPED" "$(printf '%s\n' "$out" | head -1)" "^Board service: \(RUNNING (pid [0-9]*)\|STOPPED   start it: board service start --owner\)$"
ok "status counts the agents" "$out" "^Agents: [0-9]* enrolled (board agent list)$"
no "status leaves the details out" "$out" "^user  boardsvc"
ok "status points to the details" "$out" "^Details: board service status --full$"
no "status prints no error for a dashboard that has gone away" "$out" "cannot open"
ok "status says whether the dashboard runs, with its link" "$out" "^Dashboard: \(RUNNING  http://localhost:4747\|STOPPED\)"
ok "starting the service also starts the dashboard (or reports it running)" "$(sh $SRC/setup/setup.sh start 2>&1)" "start the dashboard (read-only, as boardsvc) on port 4747\|^Dashboard: http://localhost:4747$"
ok "stopping the service also stops the dashboard (code)" "$(sed -n '/^stop_service()/,/^}/p' $SRC/setup/setup.sh)" "stop_dashboard"
ok "status --full has the details" "$(sh $SRC/setup/setup.sh status --full 2>&1)" "^user  boardsvc"

echo "== VS Code walls"
users_fn=$(sed -n '/^users()/,/^}/p' $SRC/setup/setup.sh)
verify_fn=$(sed -n '/^verify()/,/^}/p' $SRC/setup/setup.sh)
ok "setup closes the owner's home (VS Code keeps its server there)" "$users_fn" 'chmod 0700 "/home/owner"'
ok "setup closes each agent's home" "$users_fn" 'chmod 0700 "/home/$a"'
ok "check-walls: an agent cannot list the owner's home" "$verify_fn" "cannot list the owner's home"
ok "check-walls: an agent cannot list another agent's home" "$verify_fn" "cannot list another agent's home"
ok "check-walls: no owner socket an agent could use" "$verify_fn" "no socket of the owner is open to agents"
restart_fn=$(sed -n '/^  restart)/,/^    ;;/p' $SRC/setup/setup.sh)
ok "restart (what board update --owner runs) applies the user and home steps too" "$restart_fn" "users; run_dirs"
ok "setup.sh still parses" "$(sh -n $SRC/setup/setup.sh && echo parses)" "^parses$"

echo "== install list"
listed=$(sed -n 's/^CODE_FILES="\(.*\)"$/\1/p' $SRC/setup/setup.sh)
missing=""; for f in $SRC/board*.py; do b=$(basename $f); case " $listed " in *" $b "*) ;; *) missing="$missing $b" ;; esac; done
ok "setup.sh installs every board*.py" "${missing:-none}" "^none$"

echo
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
