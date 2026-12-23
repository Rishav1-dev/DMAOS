#!/bin/sh
# Tests for project switching: the registry (setup/projects.py), pause/resume/notice (board_switch.py), the service
# during a switch, and the owner commands. Throwaway folders under /tmp only; never the live board.
#   sh tests/test_projects.sh [registry|board|service|owner|turns]
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
T=/tmp/board-projects-tests
PART=${1:-all}
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); fi; }
nil() { if [ -z "$2" ]; then echo "PASS  $1"; else echo "FAIL  $1   (expected nothing)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
want() { [ "$PART" = all ] || [ "$PART" = "$1" ]; }
P() { python3 -c "import sys, json; sys.path.insert(0, '$SRC/setup'); import projects as p; c = p.load('$T/board.env'); $1" 2>&1; }
unset BOARD_GIT BOARD_GIT_LOCAL BOARD_HARDENED BOARD_RUNNER BOARD_SWITCH_NOTICE

# rfresh: a board.env like the live one, with every registry path under $T
rfresh() {
  rm -rf $T; mkdir -p $T/ws/myapp $T/etc $T/run $T/lib
  cat > $T/board.env <<EOC
PROJECT=$T/ws/myapp
CODE=$SRC
BOARD_DB=$T/lib/board.db
BOARD_OUT=$T/out
ID_DIR=$T/etc/ids
RUN_DIR=$T/run
RUNNER_DIR=$T/run
LOG=$T/log
GIT_DIR=$T/gitlegacy/repo
GIT_CONF_DIR=$T/etc/git
PROJECTS_CONF=$T/etc/projects
ACTIVE_FILE=$T/etc/active
PROJECTS_DATA=$T/lib/projects
PROJECTS_GIT=$T/gitdata/projects
SWITCH_NOTICE=$T/lib/switch-notice.json
EOC
}

if want registry; then
  echo "== registry: today's board becomes the default project; new projects get their own paths"
  rfresh
  ok "the default project is named after today's folder" "$(P 'print(p.active(c))')" "^myapp$"
  ok "it is registered with today's paths" "$(cat $T/etc/projects/myapp/project.env)" "BOARD_DB=$T/lib/board.db"
  ok "... and today's git paths" "$(cat $T/etc/projects/myapp/project.env)" "GIT_CONF_DIR=$T/etc/git"
  ok "the active file names it" "$(cat $T/etc/active)" "^myapp$"
  before=$(md5sum $T/etc/projects/myapp/project.env)
  P 'p.migrate(c)' >/dev/null
  ok "a second migration changes nothing" "$(md5sum $T/etc/projects/myapp/project.env)" "^$before$"
  ok "names: lowercase, digits, -" "$(P 'print(p.valid("scrap-1"), p.valid("Bad Name"), p.valid("-x"), p.valid("a"*41))')" "^True False False False$"
  ok "a default name is cleaned" "$(P 'c["PROJECT"] = "/x/My App_2"; print(p.default_name(c))')" "^my-app-2$"
  ok "a new project's folder sits next to the default one" "$(P 'print(p.new_paths(c, "scrap")["PROJECT"])')" "^$T/ws/scrap$"
  ok "a new project's database is its own" "$(P 'print(p.new_paths(c, "scrap")["BOARD_DB"])')" "^$T/lib/projects/scrap/board.db$"
  ok "a new project's git settings are its own" "$(P 'print(p.new_paths(c, "scrap")["GIT_CONF_DIR"])')" "^$T/etc/projects/scrap/git$"
  ok "names lists the projects" "$(P 'print(p.names(c))')" "\['myapp'\]"
  ok "the service env is the active project's" "$(P 'e = p.service_env(c); print(e["BOARD_DB"], e["PROJECT_NAME"])')" "^$T/lib/board.db myapp$"
  P 'p.register(c, "scrap", p.new_paths(c, "scrap"))' >/dev/null
  printf 'scrap\n' > $T/etc/active
  ok "after a switch the service env follows" "$(P 'print(p.service_env(c)["BOARD_DB"])')" "^$T/lib/projects/scrap/board.db$"
  ok "an unknown active name is an error, not a guess" "$(printf 'nope\n' > $T/etc/active; P 'print(p.service_env(c))')" "unknown project nope"
  printf 'myapp\n' > $T/etc/active
  # a board.env written before these keys existed names no SANDBOX_USER/SERVICE_USER: the service's defaults must survive
  # the active-project lookup (otherwise the test copy stays root-owned)
  AC="import sys, os; os.environ['DMAOS_CONF'] = '$T/board.env'; sys.path.insert(0, '$SRC/setup'); import boardd
boardd.CONF = '$T/board.env'; boardd.C.update(boardd.load_conf('$T/board.env')); a = boardd.active_conf()
print(a['SANDBOX_USER'], a['SERVICE_USER'], a['PROJECT_GROUP'], a['BOARD_DB'])"
  ok "the service's defaults survive the active-project lookup" "$(python3 -c "$AC" 2>&1)" "^sandbox boardsvc dmaos $T/lib/board.db$"
  # the same for the owner's project tool: an old board.env names no GIT_USER, so `project add` cloned as root
  # (otherwise git refuses the board's copy for gitsvc, "dubious ownership")
  ok "the project tool has the same user defaults" "$(P 'print(c["GIT_USER"], c["SYNC_USER"], c["SANDBOX_USER"], c["SERVICE_USER"], c["PROJECT_GROUP"])')" "^gitsvc gitsync sandbox boardsvc dmaos$"
  ok "an explicit empty user (tests: run as the current user) is kept" "$(printf 'GIT_USER=\n' >> $T/board.env; P 'print(repr(c["GIT_USER"]))')" "^''$"
fi

B="python3 $SRC/board.py"
SQL() { python3 -c "import sqlite3, sys; con = sqlite3.connect(sys.argv[1]); r = con.execute(sys.argv[2]).fetchall(); con.commit(); print(r)" "$@"; }
# bfresh: a throwaway board in the work phase with T1 claimed by A1
bfresh() {
  rm -rf $T; mkdir -p $T/proj $T/out $T/db
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt BOARD_AUTO_NEXT=0
  printf 'x = 1\n' > $T/proj/a.py
  $B setting phase work --as owner >/dev/null
  $B add "Task one" --files a.py --as owner >/dev/null
  $B claim T1 --as A1 >/dev/null
}

if want board; then
  echo "== board: pause records who holds what; resume moves the clock forward by the pause"
  bfresh
  ok "pause lists the work each agent holds" "$($B admin pause --to scrap 2>&1)" '"A1": \["T1"\]'
  ok "pause records the time" "$(SQL $BOARD_DB "select count(*) from settings where key='paused_at'")" "(1,)"
  OLD=$(python3 -c 'import time; print(time.time() - 7200)')
  SQL $BOARD_DB "update tasks set claimed_at=$OLD where id='T1'" >/dev/null
  SQL $BOARD_DB "update agents set last_seen=$OLD" >/dev/null
  SQL $BOARD_DB "update settings set value='$OLD' where key='paused_at'" >/dev/null
  touch -d "@${OLD%.*}" $T/proj/a.py   # the task's file too: activity counts file changes
  cp $BOARD_DB $T/db/control.db
  cp $BOARD_DB $T/db/review.db; SQL $T/db/review.db "update tasks set status='testing', reviewer='A2', stage_at=1000 where id='T1'" >/dev/null
  BOARD_DB=$T/db/review.db $B admin resume >/dev/null 2>&1
  ok "a review keeps its start: the checks that ran before the switch still count" "$(SQL $T/db/review.db "select stage_at from tasks where id='T1'")" "(1000.0,)"
  ok "resume shifts by the paused time" "$($B admin resume 2>&1)" "moved every timer forward by 2:00"
  $B status --as A2 >/dev/null 2>&1
  ok "after a 2-hour pause the task is still A1's (no takeover)" "$(SQL $BOARD_DB "select status, owner from tasks where id='T1'")" "('claimed', 'A1')"
  ok "the pause mark is gone" "$(SQL $BOARD_DB "select count(*) from settings where key='paused_at'")" "(0,)"
  ok "while paused, the board does not sweep (the clock stops)" "$(BOARD_DB=$T/db/control.db $B status --as A2 >/dev/null 2>&1; SQL $T/db/control.db "select status from tasks where id='T1'")" "claimed"
  SQL $T/db/control.db "delete from settings where key='paused_at'" >/dev/null
  BOARD_DB=$T/db/control.db $B status --as A2 >/dev/null 2>&1
  ok "control: the same board never paused would have reopened it" "$(SQL $T/db/control.db "select status from tasks where id='T1'")" "incomplete"
  ok "resume on a board that is not paused does nothing" "$($B admin resume 2>&1)" "not paused"
  echo "== board: the agents' notice rides on their next command"
  printf '{"from": "myapp", "to": "scrap", "at": 123, "held": {"A1": ["T1"]}}\n' > $T/notice.json
  export BOARD_SWITCH_NOTICE=$T/notice.json
  OUT=$($B status --as A1 2>&1)
  ok "A1 is told, first thing" "$(printf '%s\n' "$OUT" | head -1)" "^The owner switched to project scrap. Your work on myapp (T1) is saved; it continues when the owner switches back.$"
  no "only once" "$($B status --as A1 2>&1)" "The owner switched"
  ok "an agent with no held work gets the short notice" "$($B status --as A2 2>&1 | head -1)" "^The owner switched to project scrap. Run board wait for work there.$"
  no "the owner is not told" "$($B status --as owner 2>&1)" "The owner switched"
  printf '{"from": "scrap", "to": "myapp", "at": 124, "held": {}}\n' > $T/notice.json
  ok "a new switch is told again" "$($B status --as A1 2>&1 | head -1)" "^The owner switched to project myapp"
  unset BOARD_SWITCH_NOTICE
fi

if want service; then
  echo "== service: the active project per request; commands held during a switch (root; nobody plays A1)"
  if [ "$(id -u)" != 0 ] || ! id nobody >/dev/null 2>&1 || ! command -v runuser >/dev/null; then
    echo "SKIP: needs root, the nobody user and runuser"
  else
    unset BOARD_DB BOARD_OUT BOARD_ROOT
    S=$T/svc; rm -rf $T; mkdir -p $S/run $S/runner $S/ids $S/alpha $S/beta $S/dba $S/dbb $S/outa $S/outb $S/etc
    chmod 0755 $T $S $S/run $S/alpha $S/beta $S/outa $S/outb; chmod 0700 $S/runner $S/ids
    cat > $S/board.env <<EOC
PROJECT=$S/alpha
CODE=$SRC
BOARD_DB=$S/dba/b.db
BOARD_OUT=$S/outa
ID_DIR=$S/ids
RUN_DIR=$S/run
RUNNER_DIR=$S/runner
LOG=$S/boardd.log
MELTDOWN=off
SERVICE_USER=root
SANDBOX_USER=nobody
GIT_USER=
SYNC_USER=
PROJECT_GROUP=root
USERS_GROUP=$(id -gn nobody)
ALLOWED_USERS=nobody
PROJECTS_CONF=$S/etc/projects
ACTIVE_FILE=$S/etc/active
SWITCH_NOTICE=$S/notice.json
EOC
    BOARD_DB=$S/dba/b.db BOARD_OUT=$S/outa BOARD_ROOT=$S/alpha BOARD_ID_DIR=$S/ids $B admin init --agents nobody:A1 >/dev/null
    BOARD_DB=$S/dba/b.db BOARD_OUT=$S/outa BOARD_ROOT=$S/alpha $B setting phase work --as owner >/dev/null
    cp $S/dba/b.db $S/dbb/b.db; cp $S/dba/state.key $S/dbb/ 2>/dev/null
    BOARD_DB=$S/dbb/b.db BOARD_OUT=$S/outb BOARD_ROOT=$S/beta $B add "Scrap task" --files s.py --as owner >/dev/null
    python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); import projects as p; c = p.load('$S/board.env'); p.migrate(c)
p.register(c, 'beta', dict(p.project(c, 'alpha'), PROJECT='$S/beta', BOARD_DB='$S/dbb/b.db', BOARD_OUT='$S/outb'))" 2>&1
    chown -R root $S/dba $S/dbb
    DMAOS_CONF=$S/board.env python3 $SRC/setup/boardd.py & DPID=$!
    i=0; while [ $i -lt 30 ] && [ ! -S $S/run/board.sock ]; do sleep 0.2; i=$((i+1)); done
    AS() { runuser -u nobody -- env DMAOS_CONF=$S/board.env python3 $SRC/setup/board_client.py "$@" 2>&1; }
    ok "the active project (alpha) answers" "$(AS whoami)" "^A1 .*Verified"
    no "alpha has no scrap task" "$(AS status)" "Scrap task"
    touch $S/run/switching
    ok "during a switch commands are refused" "$(AS whoami)" "REFUSED: the owner is switching projects: board wait"
    (AS wait --timeout 20 > $S/wait.out) & WPID=$!
    sleep 1
    printf 'beta\n' > $S/etc/active
    rm -f $S/run/switching
    wait $WPID
    ok "a wait started during the switch returns with work in the new project" "$(cat $S/wait.out)" "Scrap task"
    ok "after the switch the service uses the new project" "$(AS status)" "Scrap task"
    (AS claim T1 >/dev/null; AS release T1 >/dev/null) ; BOARD_DB=$S/dbb/b.db BOARD_OUT=$S/outb BOARD_ROOT=$S/beta $B remove T1 --as owner >/dev/null 2>&1
    BOARD_DB=$S/dba/b.db BOARD_OUT=$S/outa BOARD_ROOT=$S/alpha $B add "Alpha work" --files al.py --approved --as owner >/dev/null 2>&1
    BOARD_DB=$S/dbb/b.db BOARD_OUT=$S/outb BOARD_ROOT=$S/beta sh -c "$B add Later --files later.py --as owner; $B claim T2 --as A2" >/dev/null 2>&1  # another agent has it: nothing for A1
    (AS wait --timeout 25 > $S/wait2.out) & WPID=$!
    i=0; while [ $i -lt 40 ] && ! pgrep -f "board.py wait --timeout 25" >/dev/null; do sleep 0.1; i=$((i+1)); done; sleep 1
    ok "(an agent waits for work)" "$(pgrep -f 'board.py wait --timeout 25')" "[0-9]"
    touch $S/run/switching; sleep 2.5
    nil "a waiting agent makes room for a switch" "$(python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); import projects as p; print(' '.join(p.busy_commands(p.load('$S/board.env'))))")"
    printf 'alpha\n' > $S/etc/active; rm -f $S/run/switching; wait $WPID
    ok "... and goes on waiting in the other project, without a new command" "$(cat $S/wait2.out)" "Alpha work"
    printf 'beta\n' > $S/etc/active
    printf '{"from": "alpha", "to": "beta", "at": 5, "held": {}}\n' > $S/notice.json
    ok "the service passes the notice on" "$(AS status | head -1)" "^The owner switched to project beta"
    kill $DPID 2>/dev/null; wait $DPID 2>/dev/null
  fi
fi

if want turns; then
  echo "== turns: a switch in the middle costs the agent no extra board command"
  # session = the agent's own commands: claim, (work), submit. With a switch away and back in between, the agent
  # runs exactly the same commands and each one does its job; the notice rides on the first of them.
  run_session() {  # $1 = with|without
    bfresh >/dev/null 2>&1
    n=0
    printf 'x = 2\n' > $T/proj/a.py
    if [ "$1" = with ]; then
      $B admin pause --to other >/dev/null
      printf '{"from": "this", "to": "other", "at": 77, "held": {"A1": ["T1"]}}\n' > $T/notice.json
      $B admin resume >/dev/null
    fi
    out=$(BOARD_SWITCH_NOTICE=$T/notice.json $B submit T1 --how "read it" --result "done" --as A1 2>&1); n=$((n+1))
    printf '%s\n' "$out" > $T.session-$1.out
    echo "$n"
  }
  A=$(run_session without); B2=$(run_session with)
  ok "the same number of agent commands with and without a switch" "$A=$B2" "^1=1$"
  ok "with a switch, the first command still does its job" "$(cat $T.session-with.out)" "Submitted T1"
  ok "... and carries the notice" "$(cat $T.session-with.out)" "^The owner switched to project other"
  ok "without a switch, the command does its job too" "$(cat $T.session-without.out)" "Submitted T1"
  no "... and carries no notice" "$(cat $T.session-without.out)" "The owner switched"
  rm -f $T.session-with.out $T.session-without.out
fi

if want owner; then
  echo "== owner: board project add | switch | list (root; a local bare repository stands in for GitHub)"
  if [ "$(id -u)" != 0 ] || ! id nobody >/dev/null 2>&1; then echo "SKIP: needs root and nobody"; else
    rfresh
    unset BOARD_DB BOARD_OUT BOARD_ROOT
    cat >> $T/board.env <<EOC
MELTDOWN=off
SERVICE_USER=root
SANDBOX_USER=nobody
GIT_USER=
SYNC_USER=
PROJECT_GROUP=$(id -gn nobody)
RUNS_DIR=$T/gitlegacy/runs
HELD_DIR=$T/gitlegacy/held
EOC
    export DMAOS_NO_DASHBOARD=1
    chmod -R g+w $T/ws/myapp   # an active project's folder is group-writable (agents work in it)
    mkdir -p $T/etc/git $T/gitlegacy/held/A $T/seed
    printf 'URL=%s\nNAME=Owner Name\nEMAIL=owner@example.test\nBRANCH=main\n' "$T/old.git" > $T/etc/git/settings
    printf 'held bytes\n' > $T/gitlegacy/held/A/manifest.json
    git init -q --bare -b main $T/scrap.git
    (cd $T/seed && git init -q -b main && printf 'S = 1\n' > s.py && git add -A && git -c user.name=s -c user.email=s@x commit -qm seed && git push -q $T/scrap.git main)
    printf 'not-a-real-token-123\n' > $T/token
    OLDENV="BOARD_DB=$T/lib/board.db BOARD_OUT=$T/out BOARD_ROOT=$T/ws/myapp"
    env $OLDENV BOARD_ID_DIR=$T/etc/ids $B admin init --agents nobody:A1 >/dev/null
    env $OLDENV $B setting phase work --as owner >/dev/null
    env $OLDENV $B add "Old task" --files a.py --as owner >/dev/null
    env $OLDENV $B claim T1 --as A1 >/dev/null
    PJ() { DMAOS_TOKEN_FILE=$T/token python3 $SRC/setup/projects.py --conf $T/board.env "$@" 2>&1 </dev/null; }
    ok "add without --yes only plans" "$(PJ add scrap --url $T/scrap.git)" "PLAN: clone $T/scrap.git"
    nil_dir=$(ls $T/ws); ok "... and creates nothing" "$nil_dir" "^myapp$"
    OUT=$(PJ add scrap --url $T/scrap.git --yes)
    ok "add creates the project" "$OUT" "board project switch scrap --owner"
    ok "its folder is a clone of the repository" "$(git -C $T/ws/scrap remote get-url origin)" "^$T/scrap.git$"
    ok "... with the repository's files" "$(cat $T/ws/scrap/s.py)" "S = 1"
    ok "its board copy is cloned too" "$(git -C $T/gitdata/projects/scrap/git/repo log -1 --format=%s)" "^seed$"
    ok "its token is its own, mode 600" "$(stat -c %a $T/etc/projects/scrap/git/token)" "^600$"
    ok "its git settings name the repository" "$(cat $T/etc/projects/scrap/git/settings)" "URL=$T/scrap.git"
    ok "... and the owner's name from the active project" "$(cat $T/etc/projects/scrap/git/settings)" "NAME=Owner Name"
    ok "one list of who is who for all projects" "$(SQL $T/identities.db "select name from identities order by name")" "A1"
    ok "... and the new project has no copy of it" "$(SQL $T/lib/projects/scrap/board.db "select count(*) from sqlite_master where name='identities'")" "0"
    ok "add does not switch" "$(cat $T/etc/active)" "^myapp$"
    ok "adding the same name again is refused" "$(PJ add scrap --url $T/scrap.git --yes)" "already exists"
    ok "a bad name is refused" "$(PJ add 'Bad Name' --url $T/scrap.git --yes)" "lowercase letters, digits and -"
    OUT=$(PJ list)
    ok "list: the default project, ACTIVE" "$OUT" "^myapp  ACTIVE  $T/ws/myapp"
    ok "list: the new one, with its repository" "$OUT" "^scrap  paused.*  $T/ws/scrap  $T/scrap.git"
    ok "list: progress per project" "$OUT" "0 of 0 modules done"
    ok "switch without --yes only plans" "$(PJ switch scrap)" "PLAN: pause myapp"
    OUT=$(PJ switch scrap --yes)
    ok "switch says what it did" "$OUT" "^ACTIVE: scrap"
    ok "the active file follows" "$(cat $T/etc/active)" "^scrap$"
    ok "the old folder is read-only for the group" "$(stat -c %A $T/ws/myapp)" "^dr.xr-"
    ok "the new folder is writable for the group" "$(stat -c %A $T/ws/scrap)" "^drwxrw"
    ok "the new folder is closed to other users (sandbox runs checks)" "$(stat -c %A $T/ws/scrap)" "^drwxrw[sS-]---$"
    ok "the notice names A1's held task" "$(cat $T/lib/switch-notice.json)" '"A1": \["T1"\]'
    ok "the old board is paused" "$(SQL $T/lib/board.db "select count(*) from settings where key='paused_at'")" "(1,)"
    no "no switch mark is left behind (checked)" "$(ls $T/run)" "switching"
    ok "switching to the active project changes nothing" "$(PJ switch scrap --yes)" "scrap is already active"
    ok "list shows the old one paused" "$(PJ list)" "^myapp  paused since"
    SQL $T/lib/board.db "update settings set value=value-3600 where key='paused_at'" >/dev/null
    BEFORE=$(SQL $T/lib/board.db "select claimed_at from tasks where id='T1'")
    ok "switching back" "$(PJ switch myapp --yes)" "^ACTIVE: myapp"
    ok "A1 still holds T1" "$(SQL $T/lib/board.db "select status, owner from tasks where id='T1'")" "('claimed', 'A1')"
    ok "its clock moved by the pause" "$(python3 -c "print(round(($(SQL $T/lib/board.db "select claimed_at from tasks where id='T1'" | tr -d '[](),') - $(printf '%s' "$BEFORE" | tr -d '[](),')) / 60))")" "^6[01]$"
    ok "the held push of the old project survived the round trip" "$(cat $T/gitlegacy/held/A/manifest.json)" "held bytes"
    ok "the old folder is writable again" "$(stat -c %A $T/ws/myapp)" "^drwxrw"
    touch $T/run/switching
    ok "a crashed switch (mark left behind) is finished by switching again" "$(PJ switch scrap --yes)" "^ACTIVE: scrap"
    no "... and the mark is gone" "$(ls $T/run)" "switching"
    ok "env prints the active project's paths" "$(PJ env)" "^PROJECT=$T/ws/scrap$"
    echo "== owner: failures clean up after themselves"
    ok "add with a repository that does not exist is refused" "$(PJ add typo --url $T/nope.git --yes)" "REFUSED"
    no "... and leaves no folder behind" "$(ls $T/ws)" "typo"
    no "... and no git settings behind" "$(ls $T/etc/projects)" "typo"
    ok "... so adding it again with the right URL works" "$(PJ add typo --url $T/scrap.git --yes)" "ADDED typo"
    mv $T/lib/projects/typo/board.db $T/lib/projects/typo/board.db.away; mkdir $T/lib/projects/typo/board.db
    ok "a switch that cannot resume the new project is refused" "$(PJ switch typo --yes)" "REFUSED"
    ok "... the old project stays active" "$(cat $T/etc/active)" "^scrap$"
    ok "... and writable" "$(stat -c %A $T/ws/scrap)" "^drwxrw"
    ok "... and not paused" "$(SQL $T/lib/projects/scrap/board.db "select count(*) from settings where key='paused_at'")" "(0,)"
    no "... and no switch mark is left" "$(ls $T/run)" "switching"
    rmdir $T/lib/projects/typo/board.db; mv $T/lib/projects/typo/board.db.away $T/lib/projects/typo/board.db
    ok "not root: refused" "$(runuser -u nobody -- python3 $SRC/setup/projects.py --conf $T/board.env list 2>&1)" "owner command: run it as root"
    unset DMAOS_NO_DASHBOARD
  fi
fi

echo "$FAILS failed"
[ $FAILS = 0 ]
