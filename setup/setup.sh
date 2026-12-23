#!/bin/sh
# setup.sh - enforced identity for the board.  MIT License (see LICENSE).
#
# The OWNER runs this as root, from the Docker Desktop Exec tab. Agents never run it.
# Without --yes every command only PRINTS what it would do. Nothing destructive; safe to re-run.
#
#   sh setup.sh install [--yes]        users, permissions, code to /opt/dmaos, database to boardsvc, IDs, service
#   sh setup.sh start   [--yes]        after a container restart: recreate missing users and dirs, start the service
#   sh setup.sh stop    [--yes]        stop the service (agents then get "service not running")
#   sh setup.sh restart [--yes]        stop and start the service (after an update)
#   sh setup.sh status                 what is installed and running (read-only)
#   sh setup.sh verify                 the wall checks (runs read attempts as each user; changes nothing)
#   sh setup.sh add-agent agentN [--yes]   one more agent (N = the next number, 1 to 9)
#   sh setup.sh regen NAME [--yes]     new ID for A1, A2 ... or owner (the old one stops working at once)
#   sh setup.sh update [--yes]         show the diff between the installed code and the source folder, then install
#   sh setup.sh git-setup [--yes]      the repository, your git name and email, the push token (asked once)
#   sh setup.sh git-status             the git settings (never the token) and the board copy's last commit
#   sh setup.sh project-clone [--yes]  compose: make the empty project folder a clone of the repository
#   sh setup.sh image                  compose: what the Dockerfile runs. Users and code become part of the image
#   sh setup.sh uninstall [--yes]      undo: stop the service, give the database back to root, restore the old link
#
# Identity, in short: agents never see, hold or type an ID. Each agent's ID sits in /etc/dmaos/ids (root only).
# The service asks the kernel which OS user is calling, takes that user's ID itself and the board checks both.
# The owner credential is shown ONCE at install (keep it in your password manager); it is stored nowhere readable.
#
# Settings (environment variables, defaults in brackets):
#   PROJECT    the project the agents work on           [two folders above this script's board folder]
#   BOARD_OUT  where the board writes state.json etc.   [/var/lib/board/out]
#   AGENTS     agent users to create                    [agent1 agent2]
#   CODE       installed board code                     [/opt/dmaos]
#   DC_VERSION pinned desktop-commander version for --install-dc   [0.3.1]

set -eu
umask 022

ME=$(cd "$(dirname "$0")" && pwd)
SRC=${SRC:-$(cd "$ME/.." && pwd)}                 # the board folder (board.py lives here)
PROJECT_GIVEN=${PROJECT:+1}
PROJECT=${PROJECT:-$(cd "$SRC/../.." && pwd)}
AGENTS=${AGENTS:-"agent1 agent2"}
CODE=${CODE:-/opt/dmaos}
DBDIR=/var/lib/board
BOARD_OUT=${BOARD_OUT:-$DBDIR/out}         # never the source folder: the board writes here, and root installs from there
CONFDIR=${DMAOS_CONFDIR:-/etc/dmaos}
# Compose: users and code are in the image, which not even root can change while it runs. $CONFDIR holds the owner's two
# files (board.env, owner.pub), read-only for the board's container; what the board itself writes is in $STATE.
IMAGE=0; STATE=$CONFDIR
if [ -f "$ME/IMAGE" ]; then IMAGE=1; STATE=/var/lib/dmaos-state; fi
PUSHDIR=/var/lib/dmaos-push           # the token's container and the setup container only
PUSHSOCK=/var/lib/dmaos-link/push.sock
VIEWDIR=/var/lib/dmaos-view           # what the dashboard's container shows
GITCONF=$STATE/git                  # settings (0644), token (gitsvc 0600), askpass.sh (root:gitsvc 0750)
GITTOP=/var/lib/dmaos
GITDIR=$GITTOP/git/repo               # the board's own copy of the repository (gitsvc 0700)
IDDIR=$STATE/ids
PEOPLE=$STATE/identities.db
RUNDIR=/run/dmaos
RUNNERDIR=/run/dmaos-runner
LOGDIR=/var/log/dmaos
PIDFILE=$RUNDIR/boardd.pid
DASHPID=$DBDIR/dashboard.pid
DASH_PORT=${DASH_PORT:-4747}
DC_VERSION=${DC_VERSION:-0.3.1}
CLIENT=/usr/local/bin/board
CONNECT=/usr/local/sbin/dmaos-connect  # root only: how an AI tool session reaches DMAOS
MCPDIR=/usr/local/lib/dmaos
MCPSERVER=$MCPDIR/mcp_server.py  # agents run it as themselves

# fixed ids, so files in Docker volumes keep their owners when the container is recreated
UID_OWNER=2000; UID_BOARDSVC=2100; UID_SANDBOX=2200; GID_DMAOS=2300; GID_USERS=2301; UID_GITSVC=2400; UID_GITSYNC=2401; UID_RUN=2500

CMD=${1:-help}; [ $# -gt 0 ] && shift

# After the first install the paths come from the saved config, so start/status/regen/verify/add-agent work when run
# from the installed copy ($CODE/setup). install and update use the source folder this script sits in.
if [ -f "$CONFDIR/board.env" ] && [ "$CMD" != install ] && [ "$CMD" != update ]; then
  PROJECT=$(sed -n 's/^PROJECT=//p' "$CONFDIR/board.env")
  BOARD_OUT=$(sed -n 's/^BOARD_OUT=//p' "$CONFDIR/board.env")
  saved=$(sed -n 's/^AGENTS=//p' "$CONFDIR/board.env")
  AGENTS=${saved:-$AGENTS}
  saved=$(sed -n 's/^GIT_DIR=//p' "$CONFDIR/board.env"); GITDIR=${saved:-$GITDIR}
  saved=$(sed -n 's/^GIT_CONF_DIR=//p' "$CONFDIR/board.env"); GITCONF=${saved:-$GITCONF}
fi
# Several projects (board project ...): the paths of the ACTIVE one. Read line by line, never eval'd. Without the
# registry (one project, as before) nothing changes; this never creates the registry.
ACTIVE_NAME=""
if [ -f "$STATE/active" ] && [ -f "$ME/projects.py" ] && [ "$CMD" != install ] && [ "$CMD" != update ]; then
  envout=$(python3 "$ME/projects.py" --conf "$CONFDIR/board.env" env 2>/dev/null) || envout=""
  while IFS='=' read -r k v; do
    case "$k" in
      PROJECT) PROJECT=$v ;;
      BOARD_OUT) BOARD_OUT=$v ;;
      BOARD_DB) DBDIR=$(dirname "$v") ;;
      GIT_DIR) GITDIR=$v ;;
      GIT_CONF_DIR) GITCONF=$v ;;
      RUNS_DIR) GITTOP=$(dirname "$v") ;;
      PROJECT_NAME) ACTIVE_NAME=$v ;;
    esac
  done <<EOF
$envout
EOF
fi
if [ $IMAGE = 1 ]; then  # board.env is fixed there: an ID on file says who joined later
  for f in "$IDDIR"/agent[1-9].id; do
    a=$(basename "$f" .id)
    case " $AGENTS " in *" $a "*) ;; *) if [ -f "$f" ]; then AGENTS="$AGENTS $a"; fi ;; esac
  done
fi
YES=0; INSTALL_DC=0; FULL=0; ARG=""
for x in "$@"; do
  case "$x" in
    --yes) YES=1 ;;
    --install-dc) INSTALL_DC=1 ;;
    --full) FULL=1 ;;
    -*) echo "unknown option $x" >&2; exit 2 ;;
    *) ARG=$x ;;
  esac
done

say()  { printf '%s\n' "$*"; }
plan() { if [ $YES = 1 ]; then say "  DO:   $*"; else say "  PLAN: $*"; fi; }
run()  { plan "$*"; if [ $YES = 1 ]; then "$@"; fi; }   # a failing step stops the script (set -e)
warn() { say "  WARNING: $*"; }
die()  { say "STOP: $*" >&2; exit 1; }

on_pc() {  # what a hijacked board must not reach is done in the setup container, which only the owner can start
  if [ $IMAGE = 1 ] && [ ! -w "$CONFDIR" ]; then
    die "not from in here. On your PC, in the DMAOS folder: docker compose run --rm setup $1"
  fi
}

need_root() { [ "$(id -u)" = 0 ] || die "run as root from the Docker Desktop Exec tab"; }

check_src() {  # root copies SRC into the installed code: it must not be a place an agent can write
  [ "${IMAGE:-0}" = 0 ] || return 0
  why=""
  rs=$(cd "$SRC" 2>/dev/null && pwd -P) || rs=$SRC
  proj=$PROJECT   # an update: the installed project, not the one guessed from where SRC is
  if [ "$CMD" = update ] && [ -z "$PROJECT_GIVEN" ] && [ -f "$CONFDIR/board.env" ]; then proj=$(sed -n 's/^PROJECT=//p' "$CONFDIR/board.env"); fi
  rp=$(cd "$proj" 2>/dev/null && pwd -P) || rp=$proj
  if [ "$rp" != / ]; then case "$rs/" in "$rp"/*) why="$SRC is inside the project folder $proj, which agents can write" ;; esac; fi
  for d in "$SRC" "$SRC/setup" "$SRC/dashboard"; do
    if [ -d "$d" ] && [ -n "$(find "$d" -maxdepth 0 -perm /022 2>/dev/null)" ]; then
      why="$d is writable by a group or by everyone (an agent could change what root installs)"
    fi
  done
  [ -n "$why" ] || return 0
  if [ $YES = 1 ]; then
    die "refusing to install from $SRC: $why. Use a copy outside the project that only root can write, for example: cp -r <board folder> /opt/dmaos-src && chmod -R go-w /opt/dmaos-src, then run its setup.sh"
  fi
  warn "$why: setup.sh will refuse to install (--yes) from here; use a root-owned copy outside the project"
}

preflight() {
  need_root
  [ -f "$SRC/board.py" ] || die "no board.py in $SRC"
  [ -d "$PROJECT" ] || die "PROJECT $PROJECT does not exist (set PROJECT=...)"
  safe_tree "$PROJECT" PROJECT; safe_tree "$BOARD_OUT" BOARD_OUT
  if [ -f "$CONFDIR/board.env" ] && [ -z "$PROJECT_GIVEN" ]; then
    die "already installed ($CONFDIR/board.env exists) and PROJECT was not given: the guessed project folder $PROJECT could be wrong. Use 'setup.sh update', or run install with PROJECT=, BOARD_OUT= and SRC= from $CONFDIR/board.env"
  fi
  check_src
  command -v useradd >/dev/null || die "useradd missing"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "python 3.9 or newer is needed (Popen user=)"
  say "Source (board folder): $SRC"
  say "Project:               $PROJECT"
  say "Exports (state.json):  $BOARD_OUT"
  say "Installed code:        $CODE"
  say "Agents:                $AGENTS"
  [ $YES = 1 ] || say "Dry run: nothing is changed. Add --yes to apply."
}

# ------------------------------------------------------------------ users and groups

ensure_group() {  # name gid
  if getent group "$1" >/dev/null; then
    [ "$(getent group "$1" | cut -d: -f3)" = "$2" ] || warn "group $1 exists with another gid (expected $2)"
  else
    run groupadd -g "$2" "$1"
  fi
}

ensure_user() {  # name uid home shell groups(comma, or - for none but its own)
  if id "$1" >/dev/null 2>&1; then
    [ "$(id -u "$1")" = "$2" ] || warn "user $1 exists with uid $(id -u "$1") (expected $2)"
    [ "$5" = - ] || run usermod -a -G "$5" "$1"
  else
    g="-G $5"; [ "$5" = - ] && g=""
    if [ "$3" = none ]; then
      run useradd -u "$2" -U -M -d "$DBDIR" -s "$4" $g "$1"
    else
      run useradd -u "$2" -U -m -d "$3" -s "$4" $g "$1"
    fi
  fi
}

agent_num() { echo "$1" | sed -n 's/^agent\([1-9]\)$/\1/p'; }

users() {
  [ $IMAGE = 0 ] || return 0
  say "Users and groups (no passwords, no sudo):"
  ensure_group dmaos $GID_DMAOS
  ensure_group boardusers $GID_USERS
  ensure_user boardsvc $UID_BOARDSVC none /usr/sbin/nologin dmaos
  # checks run in test copies, so the sandbox user needs no access to the shared project any more
  ensure_user sandbox $UID_SANDBOX /home/sandbox /usr/sbin/nologin -
  if id -nG sandbox 2>/dev/null | tr ' ' '\n' | grep -qx dmaos; then run gpasswd -d sandbox dmaos; fi
  # gitsvc alone reads the push token and pushes; gitsync moves the shared folder's git pointer with an
  # agent's rights only (group dmaos), so a hook an agent planted there gains nothing
  ensure_user gitsvc $UID_GITSVC none /usr/sbin/nologin -
  ensure_user gitsync $UID_GITSYNC none /usr/sbin/nologin dmaos
  # owner = the VS Code attach user (edits files only). It is NOT in boardusers: board commands as the owner go
  # through the Exec tab as root with the owner credential, never through an editor terminal.
  ensure_user owner $UID_OWNER /home/owner /bin/bash dmaos
  for a in $AGENTS; do
    n=$(agent_num "$a"); [ -n "$n" ] || die "agent names are agent1 ... agent9, not $a"
    ensure_user "$a" $((UID_OWNER + n)) "/home/$a" /bin/bash dmaos,boardusers
    # the user the agent's shell commands run as: it writes the project (dmaos) but is not in boardusers, so code
    # the agent runs (often written by another agent) can never reach the board as this agent
    ensure_user "$a-run" $((UID_RUN + n)) "/home/$a-run" /usr/sbin/nologin dmaos
    if id -nG "$a-run" 2>/dev/null | tr ' ' '\n' | grep -qx boardusers; then run gpasswd -d "$a-run" boardusers; fi
  done
  # homes closed to everyone else: VS Code keeps its server and connection tokens in the owner's home, and an
  # agent has no business in another agent's home
  if [ -d /home/owner ]; then run chmod 0700 "/home/owner"; fi
  for a in $AGENTS; do for h in "/home/$a" "/home/$a-run"; do if [ -d "$h" ]; then run chmod 0700 "$h"; fi; done; done
  # useradd leaves the password locked; make sure of it
  for u in boardsvc sandbox gitsvc gitsync owner $AGENTS $(for a in $AGENTS; do echo "$a-run"; done); do
    if id "$u" >/dev/null 2>&1; then run passwd -q -l "$u"; fi
  done
}

# ------------------------------------------------------------------ code, database, config

CODE_FILES="board.py board_view.py board_extra.py board_git.py board_switch.py board_v3.py board_who.py board_backup.py board_status.py board_flow.py board_checks.py board_review.py board_rounds.py board_early.py board_runtest.py board_fresh.py board_again.py board_audit.py board_audit_code.py board_map.py board_langs.py board_plan.py board_project.py board_help.py board_identity.py board_web.py board.config.json LICENSE"

stage_code() {  # dest
  mkdir -p "$1/setup" "$1/dashboard"
  for f in $CODE_FILES; do [ -f "$SRC/$f" ] && cp "$SRC/$f" "$1/$f"; done
  for f in "$SRC"/dashboard/*; do [ -f "$f" ] && cp "$f" "$1/dashboard/"; done
  cp "$SRC/setup/boardd.py" "$SRC/setup/board_client.py" "$SRC/setup/setup.sh" "$SRC/setup/gitops.py" \
     "$SRC/setup/askpass.sh" "$SRC/setup/projects.py" "$SRC/setup/dmaos_connect.py" "$SRC/setup/mcp_server.py" \
     "$SRC/setup/netguard.py" "$SRC/setup/pushd.py" "$SRC/setup/meltdown.py" "$SRC/setup/execguard.py" "$SRC/setup/commands.py" \
     "$1/setup/"  # from SRC, never run
}

install_code() {
  [ $IMAGE = 0 ] || return 0
  say "Board code -> $CODE (root:boardsvc 0750/0640; agents cannot read it, boardsvc cannot change it):"
  if [ -d "$CODE" ] && [ $YES = 1 ] && [ "$CMD" != update ]; then
    say "  $CODE exists: use 'setup.sh update' to see the diff before replacing code."
    return 0
  fi
  plan "copy $CODE_FILES dashboard/ setup/ to $CODE"
  if [ $YES = 1 ]; then
    if [ -n "${STAGED:-}" ]; then tmp=$STAGED   # update: install exactly the tree whose diff the owner just read
    else tmp=$(mktemp -d); stage_code "$tmp"; fi
    rm -rf "$CODE.new"; mv "$tmp" "$CODE.new"; STAGED=''
    [ -d "$CODE" ] && { rm -rf "$CODE.old"; mv "$CODE" "$CODE.old"; }
    mv "$CODE.new" "$CODE"
    chown -R root:boardsvc "$CODE"
    find "$CODE" -type d -exec chmod 0750 {} +
    find "$CODE" -type f -exec chmod 0640 {} +
    chown -R root:root "$CODE/setup"; chmod 0700 "$CODE/setup"; chmod 0600 "$CODE"/setup/*
    (cd "$CODE" && find . -type f ! -path './setup/*' -exec md5sum {} + | sort -k2) > "$CODE/setup/INSTALLED.md5"
    say "  installed; previous copy (if any) kept at $CODE.old"
  fi
}

move_db() {
  say "Database $DBDIR -> boardsvc only (0700 dir, 0600 files):"
  if [ -d "$DBDIR" ] && [ "$(stat -c %U "$DBDIR")" != boardsvc ]; then
    b="$DBDIR.before-r6-$(date +%Y%m%d%H%M%S)"
    run cp -a "$DBDIR" "$b"
    run chmod 0700 "$b"
  fi
  run mkdir -p "$DBDIR/backup"
  run chown -R boardsvc:boardsvc "$DBDIR"
  run chmod 0700 "$DBDIR" "$DBDIR/backup"
  if [ $YES = 1 ]; then find "$DBDIR" -type f -exec chmod 0600 {} +; else plan "chmod 0600 every file in $DBDIR"; fi
}

write_conf() {
  say "Config $CONFDIR (paths only, no secrets) and the ID store $IDDIR (root 0700):"
  run mkdir -p "$CONFDIR" "$IDDIR" "$LOGDIR"
  run chmod 0755 "$CONFDIR"
  run chmod 0700 "$IDDIR" "$LOGDIR"
  plan "write $CONFDIR/board.env"
  if [ $YES = 1 ]; then
    cat > "$CONFDIR/board.env.tmp" <<EOF
# written by setup.sh $(date '+%Y-%m-%d %H:%M'); paths only, no secrets
PROJECT=$PROJECT
CODE=$CODE
BOARD_DB=$DBDIR/board.db
BOARD_OUT=$BOARD_OUT
ID_DIR=$IDDIR
RUN_DIR=$RUNDIR
RUNNER_DIR=$RUNNERDIR
LOG=$LOGDIR/boardd.log
AGENTS=$AGENTS
SRC=$SRC
GIT_DIR=$GITDIR
GIT_CONF_DIR=$GITCONF
RUNS_DIR=$GITTOP/runs
HELD_DIR=$GITTOP/held
GIT_USER=gitsvc
SYNC_USER=gitsync
CONTAINER_NAME=${CONTAINER_NAME:-dmaos}
EOF
    [ $IMAGE = 0 ] || printf '%s\n' "STATE_DIR=$STATE" "PROJECTS_CONF=$STATE/projects" "ACTIVE_FILE=$STATE/active" \
      "PUSH_DIR=$PUSHDIR" "PUSH_SOCKET=$PUSHSOCK" >> "$CONFDIR/board.env.tmp"
    [ ! -f "$CONFDIR/board.env" ] || sed -n "/^MELTDOWN/p" "$CONFDIR/board.env" >> "$CONFDIR/board.env.tmp"  # the owner's setting
    chmod 0644 "$CONFDIR/board.env.tmp"; mv "$CONFDIR/board.env.tmp" "$CONFDIR/board.env"
  fi
}

run_dirs() {
  run mkdir -p "$RUNDIR" "$RUNNERDIR" "$BOARD_OUT"
  run chown root:boardusers "$RUNDIR"
  run chmod 0750 "$RUNDIR"
  run chown root:boardsvc "$RUNNERDIR"
  run chmod 0750 "$RUNNERDIR"
  git_dirs
}

# ------------------------------------------------------------------ git (the board commits and pushes)

git_dirs() {
  say "Git folders (R7): board copy $GITDIR (gitsvc 0700), test copies $GITTOP/runs, held bytes $GITTOP/held (root):"
  run mkdir -p "$GITTOP/git" "$GITTOP/runs" "$GITTOP/held" "$GITCONF"
  run chown root:root "$GITTOP" "$GITTOP/runs" "$GITTOP/held"
  run chmod 0711 "$GITTOP" "$GITTOP/runs"
  run chmod 0700 "$GITTOP/held"
  if [ $YES = 0 ] || id gitsvc >/dev/null 2>&1; then
    run chown gitsvc:gitsvc "$GITTOP/git"
    run chmod 0700 "$GITTOP/git"
    run chown root:gitsvc "$GITCONF"
    run chmod 0750 "$GITCONF"
    [ $IMAGE = 0 ] || return 0
    run cp "$ME/askpass.sh" "$GITCONF/askpass.sh"
    run chown root:gitsvc "$GITCONF/askpass.sh"
    run chmod 0750 "$GITCONF/askpass.sh"
    if [ -f "$GITCONF/token" ]; then run chown gitsvc:gitsvc "$GITCONF/token"; run chmod 0600 "$GITCONF/token"; fi
  fi
}

push_name() { echo "${ACTIVE_NAME:-$(basename "$PROJECT")}"; }

have_token() { if [ $IMAGE = 1 ]; then [ -f "$PUSHDIR/projects/$(push_name)/token" ]; else [ -f "$GITCONF/token" ]; fi; }

projects_py() { PYTHONDONTWRITEBYTECODE=1 python3 "$ME/projects.py" --conf "$CONFDIR/board.env" "$@"; }

git_val() { if [ -f "$GITCONF/settings" ]; then sed -n "s/^$1=//p" "$GITCONF/settings" | head -1; fi; return 0; }

git_ask() {  # asks the questions; the answers stay in shell variables until git_store
  GQ_URL=$(git_val URL); GQ_NAME=$(git_val NAME); GQ_EMAIL=$(git_val EMAIL); GQ_TOKEN=""; GQ_SKIP=1
  if [ $YES = 0 ]; then
    plan "ask the repository URL, your git name and email, then the push token (hidden; Enter keeps a saved value)"
    return 0
  fi
  if [ ! -t 0 ]; then warn "no terminal to ask in: run  board git setup --owner  in the Exec tab"; return 0; fi
  say "Git for the board (asked once; Enter keeps the value in brackets):"
  printf '  Repository URL (https://github.com/OWNER/REPO.git) [%s]: ' "$GQ_URL"; read -r x; GQ_URL=${x:-$GQ_URL}
  printf '  Your git name, commits are made under it [%s]: ' "$GQ_NAME"; read -r x; GQ_NAME=${x:-$GQ_NAME}
  printf '  Your git email [%s]: ' "$GQ_EMAIL"; read -r x; GQ_EMAIL=${x:-$GQ_EMAIL}
  if have_token; then printf '  Push token (hidden; Enter keeps the saved one): '
  else printf '  Push token (hidden; a fine-grained token for this repository only, Contents: read and write): '; fi
  stty -echo 2>/dev/null || true; read -r GQ_TOKEN; stty echo 2>/dev/null || true; echo
  case "$GQ_URL" in https://*) ;; *) die "the repository URL must start with https://" ;; esac
  [ -n "$GQ_NAME" ] && [ -n "$GQ_EMAIL" ] || die "your git name and email are needed"
  [ -n "$GQ_TOKEN" ] || have_token || die "a push token is needed"
  GQ_SKIP=0
}

git_store() {
  if [ $YES = 0 ] || [ "${GQ_SKIP:-1}" = 1 ]; then return 0; fi
  git_dirs
  printf '# written by setup.sh %s; no secrets here (the token is in ./token)\nURL=%s\nNAME=%s\nEMAIL=%s\nBRANCH=main\n' \
    "$(date '+%Y-%m-%d %H:%M')" "$GQ_URL" "$GQ_NAME" "$GQ_EMAIL" > "$GITCONF/settings.tmp"
  chmod 0644 "$GITCONF/settings.tmp"; mv "$GITCONF/settings.tmp" "$GITCONF/settings"
  if [ $IMAGE = 1 ]; then
    printf '%s\n' "$GQ_TOKEN" | projects_py save-token "$GQ_URL"
    GQ_TOKEN=""
    say "  saved. The token is in the push container's own volume: the board has no way to it"
    return 0
  fi
  if [ -n "$GQ_TOKEN" ]; then
    (umask 077; printf '%s\n' "$GQ_TOKEN" > "$GITCONF/token.tmp")
    chown gitsvc:gitsvc "$GITCONF/token.tmp"; mv "$GITCONF/token.tmp" "$GITCONF/token"
  fi
  GQ_TOKEN=""
  say "  saved: $GITCONF/settings; the token is readable only by gitsvc"
}

as_gitsvc() {
  runuser -u gitsvc -- env HOME=/nonexistent GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 \
    GIT_ASKPASS="$GITCONF/askpass.sh" DMAOS_GIT_TOKEN="$GITCONF/token" \
    git -c credential.helper= -c core.hooksPath=/dev/null "$@"
}

git_clone() {
  if [ $YES = 0 ] || [ ! -f "$GITCONF/settings" ]; then return 0; fi
  url=$(git_val URL)
  if [ $IMAGE = 1 ]; then
    projects_py first-copy || die "could not get $url. The line above says why.
  No internet, or GitHub is away: run the same command again later.
  The URL or the token is wrong: docker compose run --rm setup token
  The push container is not running: docker compose up -d"
    say "  the push container reached GitHub with the token, and the board has its copy"
  elif [ -d "$GITDIR/.git" ]; then as_gitsvc -C "$GITDIR" remote set-url origin "$url"
  else as_gitsvc clone -q "$url" "$GITDIR" || die "could not clone $url as gitsvc: the URL or the token is wrong. Type them
  again with: board git setup --owner   (compose: docker exec -it dmaos board git setup --owner), then run the setup again"; fi
  if [ $IMAGE = 1 ]; then :
  elif as_gitsvc -C "$GITDIR" ls-remote -q origin >/dev/null 2>&1; then say "  login to GitHub works (tested as gitsvc)"
  else warn "GitHub refused the login: check the token (board git setup --owner asks again)"; fi
  say "  On GitHub, protect main (Settings, Branches or Rules): block force pushes and block deletions."
  say "  Do not require pull requests: the board pushes straight to main."
  [ $IMAGE = 1 ] || say "  Then load it: board service restart --owner"
}

git_setup() {
  need_root; on_pc token
  git_ask
  if [ $YES = 0 ]; then
    plan "store them in $GITCONF (token readable only by gitsvc) and clone the repository into $GITDIR as gitsvc"
    return 0
  fi
  [ "$GQ_SKIP" = 0 ] || exit 1
  git_store; git_clone
  [ $IMAGE = 1 ] || return 0
  if [ -f "$CONFDIR/ready" ]; then say "  Pushes that waited for this: board push list --owner, then board push retry ... --owner"
  else say "The setup is not finished yet. Now run: docker compose run --rm setup"; fi
}

setgid_dirs() {  # dir: every folder keeps group dmaos for new files. Run as group dmaos: the container has no
  # CAP_FSETID, so root's own chmod g+s on a dmaos folder is silently dropped (root is not in that group)
  setpriv --regid dmaos --clear-groups -- find "$1" -type d -exec chmod g+s {} +
}

safe_tree() {  # dir name: the installer runs chgrp/chmod -R on the project and BOARD_OUT, never on a system folder
  r=$(cd "$1" 2>/dev/null && pwd -P) || r=$1
  case "$r" in
    /|/bin|/boot|/dev|/etc|/home|/lib|/lib64|/media|/mnt|/opt|/proc|/root|/run|/sbin|/srv|/sys|/tmp|/usr|/usr/*|/var|/var/lib|/workspace|/etc/*|/proc/*|/sys/*|/dev/*|/bin/*|/sbin/*|/lib/*|/boot/*|"$CODE"|"$CODE"/*)
      die "refusing: $2=$1 resolves to $r, a system folder; the installer would change the group and mode of everything under it" ;;
  esac
}

project_perms() {
  safe_tree "$PROJECT" PROJECT; safe_tree "$BOARD_OUT" BOARD_OUT
  say "Project folders: group dmaos, group-writable, new files keep the group (setgid dirs); closed to other users"
  # (checks run as sandbox, which is not in dmaos: a check must not read or import unreviewed files from the project)
  for d in "$PROJECT" "$BOARD_OUT"; do
    case "$d" in "$PROJECT"/*) continue ;; esac   # already covered by the project
    run chgrp -R dmaos "$d"
    run chmod -R g+rwX,o-rwx "$d"
    if [ $YES = 1 ]; then setgid_dirs "$d"; else plan "chmod g+s on every folder in $d"; fi
  done
  if [ $YES = 1 ] && [ "$(stat -c %G "$PROJECT")" != dmaos ]; then
    warn "the group did not stick on $PROJECT: it is probably a Windows bind mount, which ignores Linux owners."
    warn "Recreate the container with the project in a Docker volume first."
  fi
}

close_project() {  # existing installs: checks run as sandbox (not in dmaos); it must not enter the project folder
  safe_tree "$PROJECT" PROJECT
  # as group dmaos: root alone drops setgid. A failure only warns: start runs at boot and must not stop here
  run setpriv --regid dmaos --clear-groups -- chmod o-rwx "$PROJECT" || warn "could not close $PROJECT to other users (board check-walls shows it)"
}

install_client() {
  [ $IMAGE = 0 ] || return 0
  say "Client $CLIENT (relays commands; holds no secret):"
  if [ -L "$CLIENT" ]; then
    plan "remember the old link target in $CONFDIR/board.previous-link"
    [ $YES = 1 ] && readlink "$CLIENT" > "$CONFDIR/board.previous-link"
  fi
  run rm -f "$CLIENT"
  run cp "$CODE/setup/board_client.py" "$CLIENT"   # the installed copy (root-owned), never SRC again
  run chown root:root "$CLIENT"
  run chmod 0755 "$CLIENT"
}

install_connect() {
  [ $IMAGE = 0 ] || return 0
  say "Agent connection: $CONNECT (root only) and the MCP server $MCPSERVER (agents run it as themselves):"
  run cp "$CODE/setup/dmaos_connect.py" "$CONNECT"
  run chown root:root "$CONNECT"
  run chmod 0700 "$CONNECT"
  run mkdir -p "$MCPDIR"
  run chmod 0755 "$MCPDIR"
  run cp "$CODE/setup/mcp_server.py" "$MCPSERVER"
  run chown root:root "$MCPSERVER"
  run chmod 0644 "$MCPSERVER"
}

# ------------------------------------------------------------------ identities

admin() {  # runs the board's own admin tool as root, with the root-only ID store
  rc=0
  (umask 002; BOARD_DB=$DBDIR/board.db BOARD_ROOT=$PROJECT BOARD_OUT=$BOARD_OUT BOARD_ID_DIR=$IDDIR BOARD_IDENTITIES=$PEOPLE \
    PYTHONDONTWRITEBYTECODE=1 python3 "$CODE/board.py" admin "$@") || rc=$?
  chown -R boardsvc:boardsvc "$DBDIR"
  return $rc
}

one_list() {  # who is who, one list for all projects; made at the first install (an older install: moved there)
  PYTHONPATH=$CODE/setup PYTHONDONTWRITEBYTECODE=1 python3 -c 'import sys, projects; projects.identities(projects.load(sys.argv[1]))' "$CONFDIR/board.env"
}

enrolled() {  # name -> 0 when the list has an identity for it
  PEOPLE=$PEOPLE python3 - "$1" <<'EOF'
import os, sqlite3, sys
con = sqlite3.connect("file:%s?mode=ro" % os.environ["PEOPLE"], uri=True)
try:
    sys.exit(0 if con.execute("SELECT 1 FROM identities WHERE name=?", (sys.argv[1],)).fetchone() else 1)
except sqlite3.OperationalError:
    sys.exit(1)
EOF
}

move_in() {  # an install from before the board had its own containers: everything was in one volume, now $STATE
  [ -f "$STATE/board.env" ] && [ ! -f "$CONFDIR/board.env" ] || return 0
  if [ -e "$STATE/LOCKDOWN" ] || [ -e "$STATE/sealed.json" ]; then
    die "this board is locked. Unlock it first with the version you had (git checkout it, docker compose up -d --build)"
  fi
  say "An install from before: the token moves to the push container's volume, the owner's files to their own"
  AGENTS=$(sed -n 's/^AGENTS=//p' "$STATE/board.env")
  sed -n '/^MELTDOWN/p' "$STATE/board.env" > "$CONFDIR/board.env"   # the rest is written new below
  if [ -f "$STATE/owner.pub" ]; then mv "$STATE/owner.pub" "$CONFDIR/owner.pub"; fi
  for f in "$STATE"/projects/*/project.env; do if [ -f "$f" ]; then sed -i "s|=$CONFDIR/|=$STATE/|" "$f"; fi; done
  for d in "$GITCONF" "$STATE"/projects/*/git; do
    [ -f "$d/token" ] || continue
    n=$(basename "$(dirname "$d")"); [ "$d" != "$GITCONF" ] || n=$(basename "$PROJECT")
    mkdir -p "$PUSHDIR/projects/$n"
    printf 'URL=%s\nBRANCH=main\n' "$(sed -n 's/^URL=//p' "$d/settings" | head -1)" > "$PUSHDIR/projects/$n/settings"
    mv "$d/token" "$PUSHDIR/projects/$n/token"
    chmod -R go-rwx "$PUSHDIR/projects"; chown -R gitsvc:gitsvc "$PUSHDIR/projects"
  done
  mv "$STATE/board.env" "$STATE/board.env.moved"
}

OWNER_BOX=""
show_owner() {  # the last thing on the screen, also when a later step fails: the credential exists only here
  if [ -n "$OWNER_BOX" ]; then printf '%s\n' "$OWNER_BOX"; OWNER_BOX=""; fi
}

identities() {
  say "Identities (agents never see them; the owner credential is shown once, at the very end):"
  pairs=""
  [ $YES != 1 ] || one_list
  for a in $AGENTS; do
    n=$(agent_num "$a")
    if [ -f "$IDDIR/$a.id" ]; then
      say "  A$n ($a): ID on file"
    elif [ $YES = 1 ] && enrolled "A$n"; then
      say "  A$n ($a): its ID file is gone (or the board is locked: board meltdown status). A new ID: board agent new-id A$n --owner"
    else
      pairs="$pairs${pairs:+,}$a:A$n"
    fi
  done
  plan "board admin init --agents ${pairs:-(none new)}   (creates the owner credential if there is none yet)"
  if [ $YES = 1 ]; then
    trap show_owner EXIT; trap 'exit 130' INT TERM HUP
    { OWNER_BOX=$(DMAOS_OWNER_FD=3 admin init --agents "$pairs" 3>&1 >&4); } 4>&1   # everything else prints as usual
  fi
}

# ------------------------------------------------------------------ service

running() {
  [ -f "$PIDFILE" ] || return 1
  pid=$(cat "$PIDFILE" 2>/dev/null) || return 1
  [ -n "$pid" ] && grep -q boardd.py "/proc/$pid/cmdline" 2>/dev/null
}

start_service() {
  if running; then say "Service: already running (pid $(cat "$PIDFILE"))"; start_dashboard; return 0; fi
  plan "start $CODE/setup/boardd.py as root (it runs the board as boardsvc and checks as sandbox)"
  if [ $YES = 1 ]; then
    [ -d "$LOGDIR" ] || mkdir -m 0700 -p "$LOGDIR"  # somebody tidied it away
    setsid python3 "$CODE/setup/boardd.py" </dev/null >>"$LOGDIR/boardd.out" 2>&1 &
    echo $! > "$PIDFILE"
    i=0; while [ $i -lt 20 ] && [ ! -S "$RUNDIR/board.sock" ]; do sleep 0.2; i=$((i + 1)); done
    if running && [ -S "$RUNDIR/board.sock" ]; then say "  running (pid $(cat "$PIDFILE"))"
    else die "the service did not start; see $LOGDIR/boardd.out"; fi
  fi
  start_dashboard
}

stop_service() {
  if running; then
    run kill "$(cat "$PIDFILE")"   # it lets the commands that run finish, for a few seconds
    i=0; while [ $YES = 1 ] && running && [ $i -lt 60 ]; do sleep 0.2; i=$((i + 1)); done
  else say "Service: not running"; fi
  [ $YES = 1 ] && rm -f "$PIDFILE"
  stop_dashboard
  return 0
}

# ------------------------------------------------------------------ dashboard (read-only, as boardsvc)

dash_running() {
  [ -f "$DASHPID" ] || return 1
  dpid=$(cat "$DASHPID" 2>/dev/null) || return 1
  [ -n "$dpid" ] && [ -r "/proc/$dpid/cmdline" ] || return 1   # the process has gone: no error, just "not running"
  cat "/proc/$dpid/cmdline" 2>/dev/null | tr '\0' ' ' | grep -q "board.py serve"
}

port_holder() {  # port: who listens on it now ("user (pid N: command)"), empty when nobody does
  hex=$(printf '%04X' "$1"); line=''
  for f in /proc/net/tcp /proc/net/tcp6; do
    [ -r "$f" ] || continue
    l=$(awk -v h=":$hex" '$4 == "0A" && substr($2, length($2) - 4) == h { print $8, $10; exit }' "$f")
    if [ -n "$l" ]; then line=$l; break; fi
  done
  [ -n "$line" ] || return 0
  hu=${line% *}; hi=${line#* }; hp=''
  for fd in /proc/[0-9]*/fd/*; do
    if [ "$(readlink "$fd" 2>/dev/null)" = "socket:[$hi]" ]; then hp=${fd#/proc/}; hp=${hp%%/*}; break; fi
  done
  hn=$(getent passwd "$hu" 2>/dev/null | cut -d: -f1); hn=${hn:-uid $hu}
  if [ -n "$hp" ]; then echo "$hn (pid $hp: $(cat "/proc/$hp/cmdline" 2>/dev/null | tr '\0' ' ' | cut -c1-80))"
  else echo "$hn"; fi
}

dashboard_taken() {  # the port is held by something that is not the dashboard: stop loudly, never run beside a squatter
  who=$(port_holder "$DASH_PORT")
  [ -n "$who" ] || return 1
  die "dashboard port $DASH_PORT is already in use by $who, so the real dashboard cannot start. What answers there is NOT the board's dashboard: do not trust it. Stop that process (kill it as root), then run: board service restart --yes"
}

start_dashboard() {
  if dash_running; then say "Dashboard: http://localhost:$DASH_PORT"; return 0; fi
  set -- --host 0.0.0.0 --port "$DASH_PORT"
  if [ $IMAGE = 1 ]; then set -- --view "$VIEWDIR"; fi   # the page itself comes from the dashboard's own container
  plan "start the dashboard (read-only, as boardsvc) on port $DASH_PORT"
  if [ $YES = 1 ]; then
    [ $IMAGE = 1 ] || dashboard_taken || true
    # boardd.py dashboard starts it as boardsvc and stays next to it: a program that the dashboard starts is a break-in
    env -i PATH="$PATH" LANG=C.UTF-8 HOME="$DBDIR" BOARD_DB="$DBDIR/board.db" BOARD_ROOT="$PROJECT" BOARD_OUT="$BOARD_OUT" PYTHONDONTWRITEBYTECODE=1 \
      BOARD_PROJECT_NAME="$ACTIVE_NAME" DMAOS_CONF="$CONFDIR/board.env" \
      setsid python3 "$CODE/setup/boardd.py" dashboard "$DASHPID" python3 "$CODE/board.py" serve "$@" </dev/null >>"$LOGDIR/dashboard.out" 2>&1 &
    i=0; while [ $i -lt 15 ] && ! dash_running; do sleep 0.2; i=$((i + 1)); done
    if dash_running; then say "Dashboard: http://localhost:$DASH_PORT"
    else
      [ $IMAGE = 1 ] || dashboard_taken || true
      die "the dashboard did not start; see $LOGDIR/dashboard.out"
    fi
  fi
}

stop_dashboard() {
  if dash_running; then run kill "$(cat "$DASHPID")"; fi
  return 0
}

desktop_commander() {  # optional: agents connect through DMAOS's own MCP server (section 48); only for the old route
  dc=$(command -v desktop-commander || true)
  [ $INSTALL_DC = 0 ] && [ -z "$dc" ] && return 0
  say "desktop-commander (optional terminal helper; a pinned global install, not npx @latest):"
  if [ -n "$dc" ]; then
    v=$(npm ls -g --depth=0 2>/dev/null | sed -n 's/.*@wonderwhy-er\/desktop-commander@//p')
    say "  installed: $dc (version ${v:-unknown})"
  elif [ $INSTALL_DC = 1 ]; then
    run npm install -g "@wonderwhy-er/desktop-commander@$DC_VERSION"
  else
    warn "not installed globally. Re-run with --install-dc to install version $DC_VERSION (pinned)."
  fi
}

smoke() {
  [ $YES = 1 ] || return 0
  say "Smoke test:"
  for a in $AGENTS; do
    printf '  %s: ' "$a"; runuser -u "$a" -- env -i PATH="$PATH" HOME="/home/$a" LANG=C.UTF-8 "$CLIENT" whoami 2>&1 | head -1
  done
}

final_notes() {
  if [ $IMAGE = 1 ]; then
    cat <<NOTES

Next steps:
 1. Your commands, from your PC:  docker exec -it dmaos board status --owner   (it asks for your owner credential, hidden)
    Token, new project, meltdown switch, unlock, new owner credential: docker compose run --rm setup help
 2. Start agents on your PC: open a terminal in the agent folder of the DMAOS repository and run  claude
    One terminal = one agent; the board names them A1, A2 ... by itself. DMAOS never asks for your AI sign-in:
    you sign in to Claude Code yourself. More: docker exec -it dmaos board agent add help
 3. On GitHub, protect main of your project (block force pushes and deletions; no required pull requests).
 4. Check the walls:  docker exec dmaos board check-walls
NOTES
    return 0
  fi
  cat <<EOF

Next steps (nothing below was changed by this script):
 1. Owner decisions ask for your owner credential, hidden:
      board status --owner        (with compose, from your PC: docker exec -it dmaos board status --owner)
    A new one: board meltdown off --owner, then board agent new-id owner --owner (the old one stops working at once).
    Lost it? BOARD_SYSTEM.md 8.9 says what to do while the board is not locked.
 2. Start agents on your PC: open a terminal in the agent folder of the DMAOS repository and run  claude
    One terminal = one agent; the board names them A1, A2 ... by itself. DMAOS never asks for your AI sign-in:
    you sign in to Claude Code yourself. More: board agent add help
 3. On GitHub, protect main of your project (block force pushes and deletions; no required pull requests).
 4. Check the walls:  sh $CODE/setup/setup.sh verify
    With compose the container sets itself up again at every start; a hand-made container needs, after a
    restart:  sh $CODE/setup/setup.sh start --yes
Undo: sh $CODE/setup/setup.sh uninstall --yes  (users and $CODE are kept; it prints how to remove them)
EOF
}

# ------------------------------------------------------------------ verify (read-only)

try_as() {  # user expectation(yes|no) description command...
  u=$1; want=$2; what=$3; shift 3
  # a reset environment: nothing of the owner's shell (BOARD_OWNER_ID, tokens ...) reaches an agent-uid process
  if runuser -u "$u" -- env -i PATH="$PATH" HOME="/home/$u" LANG=C.UTF-8 "$@" >/dev/null 2>&1; then got=yes; else got=no; fi
  if [ "$got" = "$want" ]; then say "  ok    $u $what"; else say "  FAIL  $u $what (expected $want, got $got)"; FAILS=$((FAILS + 1)); fi
}

verify() {
  need_root
  FAILS=0
  say "Wall checks (read attempts only):"
  for a in $AGENTS; do
    try_as "$a" no  "cannot read the database"        cat "$DBDIR/board.db"
    try_as "$a" no  "cannot read the signing key"     cat "$DBDIR/state.key"
    try_as "$a" no  "cannot list the ID store"        ls "$IDDIR"
    try_as "$a" no  "cannot read who is who"          cat "$PEOPLE"
    try_as "$a" no  "cannot read the board code"      cat "$CODE/board.py"
    try_as "$a" no  "cannot reach the runner socket"  ls "$RUNNERDIR"
    try_as "$a" yes "can use the board"               "$CLIENT" whoami
    try_as "$a" no  "cannot act as the owner"         "$CLIENT" whoami --as owner
    try_as "$a" yes "can write the project"           test -w "$PROJECT"
  done
  for a in $AGENTS; do try_as "$a" no "cannot list the owner's home" ls /home/owner; done
  for a in $AGENTS; do
    if ! id "$a-run" >/dev/null 2>&1; then say "  FAIL  $a-run is missing (the agent's shell user)"; FAILS=$((FAILS + 1)); continue; fi
    try_as "$a-run" no  "cannot use the board (the agent's shell)"  "$CLIENT" whoami
    try_as "$a-run" no  "cannot reach the board socket"             ls "$RUNDIR"
    try_as "$a-run" no  "cannot list $a's home"                     ls "/home/$a"
    try_as "$a-run" no  "cannot reach the runner socket"            ls "$RUNNERDIR"
    try_as "$a-run" no  "cannot read the board code"                cat "$CODE/board.py"
    try_as "$a-run" yes "can write the project"                     test -w "$PROJECT"
  done
  if [ $IMAGE = 1 ]; then  # writes nothing: opening for writing already fails
    for p in "$CODE/board.py" "$CODE/setup/boardd.py" "$CLIENT" "$CONNECT" "$MCPSERVER" /etc/passwd "$CONFDIR/board.env" "$CONFDIR/owner.pub"; do
      if (: >> "$p") 2>/dev/null; then say "  FAIL  root can change $p"; FAILS=$((FAILS + 1)); else say "  ok    not even root can change $p"; fi
    done
    if [ -e "$PUSHDIR/projects" ]; then say "  FAIL  the push token's folder is in this container"; FAILS=$((FAILS + 1)); else say "  ok    no push token in this container"; fi
    if [ "$(ls /sys/class/net)" = lo ]; then say "  ok    this container has no network"; else say "  note  this container has a network (DMAOS_BOARD_NETWORK)"; fi
  fi
  set -- $AGENTS
  if [ $# -ge 2 ]; then try_as "$1" no "cannot list another agent's home" ls "/home/$2"; fi
  # VS Code (attached as owner) opens local sockets; none may be usable by an agent
  open=$(find /tmp /run -maxdepth 3 -type s -user owner \( -perm -o+w -o \( -group dmaos -perm -g+w \) \) 2>/dev/null)
  if [ -z "$open" ]; then say "  ok    no socket of the owner is open to agents"
  else say "  FAIL  sockets of the owner open to agents: $open"; FAILS=$((FAILS + 1)); fi
  if [ $# -ge 2 ]; then
    try_as "$1" no "cannot act as $2's label"         "$CLIENT" whoami --as "A$(agent_num "$2")"
  fi
  try_as boardsvc no  "cannot read the ID store"      ls "$IDDIR"
  try_as boardsvc no  "cannot change who is who"      test -w "$PEOPLE"
  try_as boardsvc no  "cannot change its own code"    test -w "$CODE/board.py"
  try_as boardsvc yes "can read the database"         test -r "$DBDIR/board.db"
  try_as sandbox  no  "cannot read the database"      cat "$DBDIR/board.db"
  try_as sandbox  no  "cannot read the board code"    cat "$CODE/board.py"
  try_as sandbox  no  "cannot write the project"      test -w "$PROJECT"
  try_as sandbox  no  "cannot read the project"       ls "$PROJECT"
  for a in $AGENTS; do
    try_as "$a" no "cannot read the git token"        cat "$GITCONF/token"
    try_as "$a" no "cannot list the board copy"       ls "$GITDIR"
    try_as "$a" no "cannot list the held bytes"       ls "$GITTOP/held"
  done
  try_as boardsvc no  "cannot read the git token"     cat "$GITCONF/token"
  if id gitsvc >/dev/null 2>&1; then
    if [ "$(id -G gitsvc)" = "$(id -g gitsvc)" ]; then say "  ok    gitsvc is in no group but its own"
    else say "  FAIL  gitsvc is in other groups: $(id -nG gitsvc)"; FAILS=$((FAILS + 1)); fi
  fi
  for u in boardsvc sandbox gitsvc gitsync owner $AGENTS; do
    if id -nG "$u" 2>/dev/null | tr ' ' '\n' | grep -qx sudo; then say "  FAIL  $u is in sudo"; FAILS=$((FAILS + 1)); fi
  done
  if running; then say "  ok    service running"; else say "  FAIL  service not running"; FAILS=$((FAILS + 1)); fi
  say "$FAILS failed"
  [ $FAILS = 0 ]
}

# ------------------------------------------------------------------ commands

case "$CMD" in
  image)  # the Dockerfile: everything that must not change while the board runs
    need_root
    YES=1; AGENTS="agent1 agent2 agent3 agent4 agent5 agent6 agent7 agent8 agent9"
    mkdir -p "$DBDIR" "$CONFDIR" /workspace/project
    users; install_code; install_client; install_connect
    : > "$CODE/setup/IMAGE"
    python3 -m compileall -q "$CODE"   # nothing can write them later: without them every board command compiles the board again
    chown -R root:boardsvc "$CODE/__pycache__"
    # the two small containers get only their own program (they do not run as root)
    mkdir -p "$CODE-push" "$CODE-view"
    cp "$CODE/setup/pushd.py" "$CODE/setup/gitops.py" "$CODE/setup/askpass.sh" "$CODE-push/"
    cp -r "$CODE/board_view.py" "$CODE/setup/netguard.py" "$CODE/dashboard" "$CODE-view/"
    chown -R root:gitsvc "$CODE-push"; chmod 0750 "$CODE-push" "$CODE-push/askpass.sh"; chmod 0640 "$CODE-push"/*.py
    chown -R root:boardsvc "$CODE-view"; chmod -R u=rwX,g=rX,o= "$CODE-view"
    # a new volume starts as the folder it is mounted on: owner and rights are set here
    mkdir -p "$LOGDIR" "$GITTOP" "$PUSHDIR" "$(dirname "$PUSHSOCK")" "$VIEWDIR" /var/lib/dmaos-state
    chmod 0700 "$LOGDIR" "$PUSHDIR" "$VIEWDIR" "$DBDIR"; chmod 0711 "$(dirname "$PUSHSOCK")"
    chown boardsvc:boardsvc "$VIEWDIR" "$DBDIR"; chown gitsvc:gitsvc "$PUSHDIR" "$(dirname "$PUSHSOCK")"
    ;;
  install)
    on_pc ""
    preflight
    if [ $IMAGE = 1 ]; then move_in; fi
    if [ ! -f "$GITCONF/settings" ] || { [ $IMAGE = 1 ] && ! have_token; }; then
      say "Git first: the board commits and pushes what passed review, so it asks for that before anything else."
      plan "ask the git details and the token first (the same questions as: board git setup --owner)"
      if [ $YES = 1 ]; then git_ask; fi
    fi
    users; write_conf; run_dirs; install_code; move_db; project_perms; install_client; install_connect; desktop_commander
    git_store; git_clone
    if [ $YES = 1 ] && [ $IMAGE = 1 ]; then  # the setup container: the board starts by itself in its own one
      identities; sh "$0" project-clone --yes
      : > "$CONFDIR/ready"
      i=0; while [ $i -lt 30 ] && [ -z "$(find "$VIEWDIR" -name state.json -newer "$CONFDIR/ready" 2>/dev/null)" ]; do sleep 1; i=$((i + 1)); done
      if [ $i -lt 30 ]; then say "The board is running. Dashboard: http://localhost:$DASH_PORT"
      else warn "the board has not answered yet: docker compose up -d, then docker compose logs"; fi
      final_notes
    elif [ $YES = 1 ]; then
      identities; start_service; smoke
      if [ "${CLONE_PROJECT:-0}" = 1 ]; then sh "$0" project-clone --yes; fi   # dmaos-setup: before the credential
      final_notes
    else say "Then: issue IDs (board admin init), start the service, smoke-test. Add --yes to do all of it."; fi
    ;;
  project-clone)
    # compose: the agents' shared project folder becomes a clone of the repository, made from the board's own copy
    # (so no token is needed here); its origin is the repository, as the safety guard requires
    need_root
    url=$(git_val URL)
    [ -n "$url" ] || die "git is not set up: board git setup --owner"
    [ -d "$GITDIR/.git" ] || die "the board's copy $GITDIR is not cloned yet: board git setup --owner"
    if [ -d "$PROJECT/.git" ]; then say "Project folder $PROJECT is a clone already: nothing to do"; exit 0; fi
    [ -z "$(ls -A "$PROJECT" 2>/dev/null)" ] || die "$PROJECT is not empty and not a clone: move its files away first"
    plan "clone $url into $PROJECT (from the board's copy; no token needed) and give it to group dmaos"
    if [ $YES = 1 ]; then
      mkdir -p "$PROJECT"
      # the copy belongs to gitsvc: trust exactly that folder, through a throwaway global config (the clone's helper
      # process reads it too); --no-local copies the files (a local clone would hard-link the board copy's own files)
      tmpcfg=$(mktemp)
      printf '[safe]\n\tdirectory = %s\n\tdirectory = %s/.git\n' "$GITDIR" "$GITDIR" > "$tmpcfg"
      GIT_CONFIG_GLOBAL="$tmpcfg" git clone -q --no-local "$GITDIR" "$PROJECT" || { rm -f "$tmpcfg"; die "could not clone the board's copy into $PROJECT"; }
      rm -f "$tmpcfg"
      git -C "$PROJECT" remote set-url origin "$url"
      chgrp -R dmaos "$PROJECT"
      chmod -R g+rwX,o-rwx "$PROJECT"
      setgid_dirs "$PROJECT"
      say "  $PROJECT is a clone of $url"
    fi
    ;;
  start)
    need_root
    [ -f "$CONFDIR/board.env" ] && [ -d "$CODE" ] || die "not installed: run setup.sh install first"
    # SRC is the installed copy when run from $CODE/setup; users and dirs may be gone after a restart
    users; run_dirs; close_project; start_service
    ;;
  stop)
    need_root; stop_service ;;
  restart)
    need_root
    [ -f "$CONFDIR/board.env" ] && [ -d "$CODE" ] || die "not installed: run setup.sh install first"
    stop_service
    i=0; while [ $YES = 1 ] && running && [ $i -lt 25 ]; do sleep 0.2; i=$((i + 1)); done
    users; run_dirs; close_project   # like start: wall changes in a new setup.sh (users, homes, folders) apply on every restart
    start_service
    ;;
  status)
    need_root
    [ -f "$GITCONF/settings" ] || say "Git is not set up: board git setup --owner"
    if running; then say "Board service: RUNNING (pid $(cat "$PIDFILE"))"
    else say "Board service: STOPPED   start it: board service start --owner"; fi
    if dash_running; then say "Dashboard: RUNNING  http://localhost:$DASH_PORT"
    else say "Dashboard: STOPPED   it starts with the service"; fi
    say "Agents: $(ls "$IDDIR" 2>/dev/null | grep -c '\.id$') enrolled (board agent list)"
    [ -n "$ACTIVE_NAME" ] && say "Project: $ACTIVE_NAME  $PROJECT"
    if [ $FULL = 0 ]; then say "Details: board service status --full"; exit 0; fi
    for u in boardsvc sandbox owner $AGENTS; do
      if id "$u" >/dev/null 2>&1; then say "user  $u: $(id "$u")"; else say "user  $u: missing"; fi
    done
    for p in "$CODE" "$DBDIR" "$IDDIR" "$RUNDIR" "$RUNNERDIR" "$CLIENT"; do
      if [ -e "$p" ]; then say "path  $(stat -c '%A %U:%G' "$p") $p"; else say "path  missing $p"; fi
    done
    if running; then say "service: running (pid $(cat "$PIDFILE"))"; else say "service: not running"; fi
    [ -d "$CODE" ] && admin list
    ;;
  verify)
    verify ;;
  git-setup)
    git_setup ;;
  dashboard-restart)
    need_root
    stop_dashboard
    i=0; while [ $YES = 1 ] && dash_running && [ $i -lt 25 ]; do sleep 0.2; i=$((i + 1)); done
    if [ $YES = 0 ]; then plan "stop the dashboard"; fi
    start_dashboard
    ;;
  git-status)
    need_root
    if [ ! -f "$GITCONF/settings" ]; then say "Git is not set up: board git setup --owner"; exit 0; fi
    say "Repository: $(git_val URL)"
    say "Commits as: $(git_val NAME) <$(git_val EMAIL)>, branch $(git_val BRANCH)"
    if [ $IMAGE = 1 ]; then say "Token:      in the push container (docker logs dmaos-push shows every push)"
    elif [ -f "$GITCONF/token" ]; then say "Token:      saved ($(stat -c '%U %a' "$GITCONF/token"); never shown)"
    else say "Token:      MISSING: board git setup --owner"; fi
    if [ -d "$GITDIR/.git" ]; then say "Board copy: $(as_gitsvc -C "$GITDIR" log -1 --format='%h %s' 2>/dev/null || echo 'no commit yet')"
    else say "Board copy: not cloned yet: board git setup --owner"; fi
    say "Waiting pushes: board push list"
    ;;
  add-agent)
    need_root
    n=$(agent_num "$ARG"); [ -n "$n" ] || die "usage: setup.sh add-agent agentN   (N = 1 to 9)"
    if [ "$n" -gt 1 ] && ! printf ' %s ' "$AGENTS" | grep -q " agent$((n - 1)) "; then die "add agent$((n - 1)) first (labels follow the order)"; fi
    case " $AGENTS " in *" $ARG "*) ;; *) AGENTS="$AGENTS $ARG" ;; esac
    users
    # only this line (with compose none: the ID below is the record): the source folder, the container name and the first project's paths stay as the install wrote them
    if [ $IMAGE = 1 ]; then :
    elif [ -f "$CONFDIR/board.env" ]; then run sed -i "s|^AGENTS=.*|AGENTS=$AGENTS|" "$CONFDIR/board.env"; else write_conf; fi
    if [ $YES = 1 ]; then identities; else plan "issue the ID for A$n into $IDDIR/$ARG.id"; fi
    say "Agents connect by themselves: board agent add help"
    ;;
  regen)
    need_root
    [ -n "$ARG" ] || die "usage: setup.sh regen A1|A2|...|owner"
    case "$ARG" in [Oo]wner) on_pc owner-id ;; esac
    plan "board admin regen $ARG (the old ID stops working at once)"
    if [ $YES = 1 ]; then
      case "$ARG" in [Oo]wner) admin regen owner ;; *) "$CLIENT" agent new-id "$ARG" --yes ;; esac  # the service asks for the owner credential
    fi
    ;;
  update)
    need_root
    [ $IMAGE = 0 ] || die "the code is part of the image, so nothing in here can change it. On your PC, in the DMAOS folder: git pull; docker compose up -d --build"
    [ -d "$CODE" ] || die "not installed"
    check_src
    tmp=$(mktemp -d); stage_code "$tmp"
    say "Diff from the installed code ($CODE) to the source ($SRC):"
    diff -ru -x INSTALLED.md5 "$CODE" "$tmp" || true
    if [ $YES = 1 ]; then
      STAGED=$tmp; install_code   # the staged tree that was diffed, not a second copy from SRC
      # remember the source folder (board update uses it) and refresh the client (/usr/local/bin/board)
      if grep -q '^SRC=' "$CONFDIR/board.env"; then sed -i "s|^SRC=.*|SRC=$SRC|" "$CONFDIR/board.env"
      else echo "SRC=$SRC" >> "$CONFDIR/board.env"; fi
      install_client; install_connect
      say "Load it with one command: board service restart --yes   (board update --yes does both next time)"
    else rm -rf "$tmp"; say "Read the diff above. To install it: setup.sh update --yes"; fi
    ;;
  uninstall)
    need_root
    [ $IMAGE = 0 ] || die "on your PC, in the DMAOS folder: docker compose down   (with -v it deletes the board and all data too)"
    stop_service
    if [ -f "$CONFDIR/board.previous-link" ]; then
      run rm -f "$CLIENT"
      run ln -s "$(cat "$CONFDIR/board.previous-link")" "$CLIENT"
    fi
    run chown -R root:root "$DBDIR"
    say "Kept (remove by hand if wanted): users (userdel -r agent1 ...), $CODE, $CONFDIR, project group ownership."
    ;;
  *)
    sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
    ;;
esac
