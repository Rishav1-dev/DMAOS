#!/bin/sh
# Tests for the owner commands: board help --owner|--agent, the client's root commands (agent, service, update,
# check-walls) and the --owner flag. Throwaway boards and a fake setup.sh: nothing real is installed or restarted.
#   sh tests/test_owner_cmds.sh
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
out=$(C agent add help)
ok "agent add help: DMAOS never handles sign-ins" "$out" "DMAOS never asks for, sees or stores your Claude sign-in or API key"
ok "agent add help: the user signs in to Claude Code themselves" "$out" "sign in with your own plan or API key"
ok "agent add help: compose install: the agent folder of your clone" "$out" "Do NOT copy it out of the container"
ok "agent add help: copy the folder from your PC clone, not the container" "$out" "own clone of the DMAOS repository on your PC"
no "agent add help: no docker cp from the container" "$out" "docker cp"
ok "agent add help: what the two files do" "$out" "switches off Claude Code's own PC tools"
ok "agent add help: each agent is a terminal" "$out" '^  cd "<your DMAOS clone>\\agent"$'
ok "agent add help: ... running claude" "$out" "^  claude$"
ok "agent add help: no IDs, no config edits" "$out" "no IDs, no config edits"
ok "agent add help: check the connection" "$out" "/mcp"
ok "agent add help: one account, one shared limit" "$out" "share its usage limit"
ok "agent add help: a dropped agent comes back" "$out" "comes back as the same agent"
ok "agent add help: an example" "$out" "^Example:"
no "agent add help: no app instances any more" "$out" "user-data-dir"
no "agent add help: runs nothing" "$out" "SETUP"
ok "owner help lists agent add help" "$($B help --owner)" "board agent add help"
ok "agent add --yes does it" "$(C agent add agent3 --yes)" "^SETUP add-agent agent3 --yes$"
ok "a habitual --as owner is ignored" "$(C agent add agent3 --as owner --yes)" "^SETUP add-agent agent3 --yes$"
ok "agent new-id: only the plan" "$(C agent new-id A1)" "^SETUP regen A1$"
ok "agent new-id owner" "$(C agent new-id owner --yes)" "^SETUP regen owner --yes$"
no "an agent's new ID is the service's work, not root's" "$(BOARD_OWNER_ID=x C agent new-id A1 --yes 2>&1)" "SETUP regen"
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
[ "$(md5sum /etc/dmaos/board.env 2>/dev/null)" = "$before" ] && r=same || r=changed
ok "a dry-run setup.sh update leaves board.env alone" "$r" "^same$"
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
ok "the decision lines say --owner" "$out" "^To approve:                 board plan approve --version 1 --owner$"
ok "... and the reject line" "$out" '^To reject:                  board plan reject --version 1 --owner --reason "what is wrong"$'
ok "--as owner still works" "$($B plan approve --version 1 --as owner)" "^PLAN v1 APPROVED"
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
ok "status starts with RUNNING or STOPPED (after the git line, while git is not set up)" "$(printf '%s\n' "$out" | grep -v '^Git is not set up' | head -1)" "^Board service: \(RUNNING (pid [0-9]*)\|STOPPED   start it: board service start --owner\)$"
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
ok "setup closes each agent's home (and its shell user's)" "$users_fn" 'for h in "/home/$a" "/home/$a-run"; do'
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

echo "== R7: git setup, git first, walls"
fresh
mkdir -p $T/code/setup
printf '#!/bin/sh\necho "SETUP $*"\n' > $T/code/setup/setup.sh
conf $T/board.env $T/code $T/src
ok "owner help lists git setup" "$($B help --owner)" "board git setup --owner"
ok "owner help lists git status" "$($B help --owner)" "board git status"
ok "owner help lists the push decisions" "$($B help --owner)" "board push list|approve|reject|retry KEY --owner"
ok "git setup shows the plan" "$(C git setup)" "^SETUP git-setup$"
ok "git setup --owner does it" "$(C git setup --owner)" "^SETUP git-setup --yes$"
ok "git status" "$(C git status)" "^SETUP git-status$"
ok "client: --owner on git means --yes" "$(FL git setup --owner)" "^git setup --yes$"
ok "without the client git is refused" "$($B git status --as A1)" "owner command: run it as root"
SS() { env DMAOS_CONFDIR=$T/etc sh $SRC/setup/setup.sh "$@" 2>&1 </dev/null; }
# a real project folder: install refuses to guess one (the guess from this checkout can be /, a system folder)
mkdir -p $T/proj
out=$(PROJECT=$T/proj SS install)
no "install never plans a change to a system folder" "$out" "chgrp -R dmaos /$"
ok "install refuses PROJECT=/ (it would chgrp/chmod the whole system)" "$(PROJECT=/ SS install)" "refusing: PROJECT=/"
ok "install asks for git first (its first planned step)" "$(printf '%s\n' "$out" | grep -m1 'PLAN:')" "git details and the token first"
ok "install plans the user gitsvc" "$out" "gitsvc"
ok "install plans the user gitsync" "$out" "gitsync"
if id -nG sandbox 2>/dev/null | tr ' ' '\n' | grep -qx dmaos; then
  ok "install takes sandbox out of the project group" "$out" "gpasswd -d sandbox dmaos"
fi
ok "install plans the git folders" "$out" "/var/lib/dmaos/held"
ok "git-setup without --yes only plans" "$(SS git-setup)" "PLAN: ask the repository URL"
ok "status says first that git is not set up" "$(SS status | head -1)" "^Git is not set up: board git setup --owner$"
ok "setup.sh parses" "$(sh -n $SRC/setup/setup.sh && echo parsed)" "^parsed$"
missing=""
for f in gitops.py askpass.sh boardd.py board_client.py setup.sh meltdown.py netguard.py execguard.py commands.py; do
  sed -n '/^stage_code()/,/^}/p' $SRC/setup/setup.sh | grep -q "$f" || missing="$missing $f"
done
ok "update/install copy every setup file" "${missing:-none}" "^none$"
missing=""  # 2026-12-22: the public repo lacked setup/netguard.py, so a fresh install could not start the service
for f in $(sed -n '/^stage_code()/,/^}/p' $SRC/setup/setup.sh | grep -o '\$SRC/setup/[a-z_]*\.[a-z]*' | sed 's|.*/||'); do
  [ -f "$SRC/setup/$f" ] || missing="$missing $f"
done
for f in $(sed -n 's/^CODE_FILES="\(.*\)"/\1/p' $SRC/setup/setup.sh); do [ -f "$SRC/$f" ] || missing="$missing $f"; done
ok "every file the install copies is in this folder" "${missing:-none}" "^none$"
echo "== project switching: owner commands"
fresh
mkdir -p $T/code/setup
printf '#!/bin/sh\necho "SETUP $*"\n' > $T/code/setup/setup.sh
printf 'import sys\nprint("PROJECTS " + " ".join(sys.argv[1:]))\n' > $T/code/setup/projects.py
conf $T/board.env $T/code $T/src
ok "owner help lists project add" "$($B help --owner)" "board project add NAME --owner"
ok "owner help lists project switch" "$($B help --owner)" "board project switch NAME --owner"
ok "owner help lists project list" "$($B help --owner)" "board project list"
ok "project list runs projects.py as root" "$(C project list)" "^PROJECTS list$"
ok "project add --owner does it" "$(C project add scrap --owner)" "^PROJECTS add scrap --yes$"
ok "project switch without --owner only plans" "$(C project switch scrap)" "^PROJECTS switch scrap$"
ok "project switch --owner does it" "$(C project switch scrap --owner)" "^PROJECTS switch scrap --yes$"
ok "an agent's project command is refused" "$($B project list --as A1)" "owner command: run it as root in the Docker Desktop Exec tab"
rm -rf $T/etc; mkdir -p $T/etc $T/wsx/alpha $T/wsx/beta
cat > $T/etc/board.env <<EOC
PROJECT=$T/wsx/alpha
CODE=$SRC
BOARD_DB=$T/dbx/board.db
BOARD_OUT=$T/out
ID_DIR=$T/etc/ids
RUN_DIR=$T/run
RUNNER_DIR=$T/run
LOG=$T/log
AGENTS=agent1 agent2
PROJECTS_CONF=$T/etc/projects
ACTIVE_FILE=$T/etc/active
PROJECTS_DATA=$T/dbx/projects
PROJECTS_GIT=$T/gitx
EOC
python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); import projects as p; c = p.load('$T/etc/board.env'); p.migrate(c); p.register(c, 'beta', p.new_paths(c, 'beta'))"
printf 'beta\n' > $T/etc/active
SS() { env DMAOS_CONFDIR=$T/etc sh $SRC/setup/setup.sh "$@" 2>&1 </dev/null; }
ok "setup.sh status names the active project and its folder" "$(SS status)" "^Project: beta  $T/wsx/beta$"
ok "setup.sh follows the active project's git settings" "$(SS git-status)" "Git is not set up"
ok "dashboard-restart without --yes plans the restart" "$(SS dashboard-restart)" "PLAN: stop the dashboard"
ok "the dashboard is started with the project's name" "$(sed -n '/^start_dashboard()/,/^}/p' $SRC/setup/setup.sh)" "BOARD_PROJECT_NAME="
ok "check-walls: agents cannot read the token" "$(cat $SRC/setup/setup.sh)" "cannot read the git token"
ok "check-walls: sandbox cannot write the project" "$(cat $SRC/setup/setup.sh)" 'try_as sandbox  no  "cannot write the project"'
ok "check-walls: sandbox cannot read the project" "$(cat $SRC/setup/setup.sh)" 'try_as sandbox  no  "cannot read the project"'
ok "install closes the project to other users (sandbox runs checks)" "$(sed -n '/^project_perms()/,/^}/p' $SRC/setup/setup.sh)" "chmod -R g+rwX,o-rwx"
ok "start and restart close the project (existing installs; they load the saved project path)" "$(sed -n '/^  start)/,/^  uninstall)/p' $SRC/setup/setup.sh | grep -c "users; run_dirs; close_project")" "^2$"
no "update never closes the project (its PROJECT is a guess from SRC: / on LIVE)" "$(sed -n '/^  update)/,/^    ;;/p' $SRC/setup/setup.sh)" "close_project"
ok "... the top folder: other users cannot enter it, as group dmaos (root alone would drop setgid: no CAP_FSETID)" "$(sed -n '/^close_project()/,/^}/p' $SRC/setup/setup.sh)" 'run setpriv --regid dmaos --clear-groups -- chmod o-rwx "$PROJECT"'

echo "== wrong-command hint"
fresh
mkdir -p $T/code/setup $T/run
conf $T/board.env $T/code
HINT="use board help --owner / board help --agent to view board commands"
RC() { "$@" >/dev/null 2>&1; echo "rc=$?"; }
out=$($B status xyz 2>&1)
ok "a stray word gets the hint" "$out" "$HINT"
ok "... and says what was wrong" "$out" "unrecognized arguments: xyz"
no "... without the usage dump" "$out" "{status,show,"
ok "... and exits 2" "$(RC $B status xyz)" "^rc=2$"
ok "an unknown command gets the hint" "$($B statuss 2>&1)" "$HINT"
out=$($B dvide 2>&1)
ok "an unknown command is named plainly" "$out" "^board: invalid command: dvide$"
no "... without the list of choices" "$out" "choose from"
no "... without argparse's inner name" "$out" "argument cmd"
out=$($B push xyz --as owner 2>&1)
ok "a bad choice is named plainly" "$out" "^board push: invalid choice: xyz$"
no "... without the list of choices" "$out" "choose from"
out=$(python3 $SRC/setup/projects.py xyz 2>&1)
ok "a bad project command is named plainly" "$out" "^board project: invalid command: xyz$"
no "... without the list of choices" "$out" "choose from"
ok "... and exits 2" "$(RC $B statuss)" "^rc=2$"
ok "a bad choice gets the hint" "$($B push xyz --as owner 2>&1)" "$HINT"
ok "a missing argument gets the hint" "$($B show 2>&1)" "$HINT"
ok "... and exits 2" "$(RC $B show)" "^rc=2$"
ok "an unknown owner command gets the hint" "$(C project xyz)" "$HINT"
ok "a bad project command gets the hint" "$(python3 $SRC/setup/projects.py add 2>&1)" "$HINT"
ok "... and exits 2" "$(RC python3 $SRC/setup/projects.py add)" "^rc=2$"
ok "plain help still works" "$($B help)" "board help --owner   commands for the owner"
ok "the hint is one text: board_help" "$(cat $SRC/board_help.py)" "$HINT"
ok "the hint is one text: client" "$(cat $SRC/setup/board_client.py)" "$HINT"
ok "the hint is one text: projects" "$(cat $SRC/setup/projects.py)" "$HINT"

echo
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
