#!/bin/sh
# Tests for the one-command install: compose.yaml, Dockerfile, .dockerignore, docker/entrypoint.sh,
# docker/dmaos-setup.sh and setup.sh project-clone. Throwaway folders under /tmp only; nothing is built or started
# (tests/test_containers.sh does that, on the PC).
#   sh tests/test_compose.sh [files|entry|clone]
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
T=/tmp/board-compose-tests
PART=${1:-all}
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
want() { [ "$PART" = all ] || [ "$PART" = "$1" ]; }

if want files; then
  echo "== files: compose.yaml, Dockerfile, .dockerignore"
  # one service's own lines, with the shared ones it takes over
  Y=$(cat $SRC/compose.yaml 2>&1)
  svc() { sed -n '/^x-every/,/^x-small/p' $SRC/compose.yaml; sed -n "/^  $1:\$/,/^  [a-z]*:\$/p" $SRC/compose.yaml; }
  B=$(svc dmaos); P=$(svc push); D=$(svc dashboard); U=$(svc setup)
  for x in "read_only: true" "cap_drop: \[ALL\]" "no-new-privileges:true" "init: true" "restart: unless-stopped"; do ok "every container: $x" "$(sed -n '/^x-every/,/^x-small/p' $SRC/compose.yaml)" "$x"; done
  ok "... and every service takes that over" "$(grep -c '<<: \*every\|<<: \*small' $SRC/compose.yaml)" "^5$"
  ok "the board is named dmaos (agent/.mcp.json points at it)" "$B" "container_name: dmaos$"
  ok "the board has no network" "$B" 'network_mode: "${DMAOS_BOARD_NETWORK:-none}"'
  no "... and no port" "$B" "ports:"
  no "... and nothing of the token's volume" "$B" "push:/"
  ok "... your switch and key: read only" "$B" "owner:/etc/dmaos:ro"
  ok "... only the six rights it needs" "$B" "cap_add: \[CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID, KILL\]"
  ok "... process limit" "$B" "pids_limit: 512"
  ok "... memory limit" "$B" "mem_limit: 8g"
  ok "... per-user process cap: nproc 100 (an agent cannot fork-bomb the container)" "$B" "nproc: { soft: 100, hard: 100 }"
  for v in workspace:/workspace board:/var/lib/board config:/var/lib/dmaos-state gitdata:/var/lib/dmaos homes:/home logs:/var/log/dmaos view:/var/lib/dmaos-view; do
    ok "volume $v" "$B" "      - $v$"
  done
  ok "the push container holds the token, not as root" "$P" 'user: "2400:2400"'
  ok "... in its own volume" "$P" "push:/var/lib/dmaos-push"
  for x in workspace: board: config: owner: view: ports:; do no "... and gets no $x" "$P" "      - $x\|^    $x"; done
  ok "the dashboard is only on this PC, port changeable" "$D" '"127.0.0.1:${DMAOS_PORT:-4747}:4747"'
  ok "... reads the board's data and cannot write it, not as root" "$D" "view:/var/lib/dmaos-view:ro"
  ok "... as an ordinary user" "$D" 'user: "2100:2100"'
  for x in workspace: board: config: owner: push: link:; do no "... and gets no $x" "$D" "      - $x"; done
  no "neither has any right of root" "$P$D" "cap_add"
  ok "the two are on networks of their own" "$P" "networks: \[github\]"
  ok "... each" "$D" "networks: \[dashboard\]"
  ok "the setup runs only when the owner starts it" "$U" 'profiles: \[setup\]'
  ok "... and has no network either" "$U" "network_mode: none"
  for v in workspace board config gitdata homes logs view link owner push; do
    ok "volume $v has a fixed name, dmaos-$v (never the folder-based dmaos_$v of a hand-made container)" "$Y" "^    name: dmaos-$v$"
  done
  ok "the project folder for a fresh install" "$Y" "PROJECT: /workspace/project"
  ok "the dashboard files outside the project" "$Y" "BOARD_OUT: /var/lib/board/out"
  ok "the container name for the help text" "$Y" "CONTAINER_NAME: dmaos"
  no "no Docker socket in any container" "$Y" "docker.sock"
  no "not privileged" "$Y" "privileged: true"
  D=$(cat $SRC/Dockerfile 2>&1)
  ok "Debian 12 slim" "$D" "^FROM debian:bookworm-slim"
  ok "the board's tools" "$D" "python3 git ca-certificates procps passwd util-linux"
  ok "Node for JavaScript projects, more by build argument" "$D" 'nodejs npm $EXTRA_PACKAGES'
  ok "users and code become part of the image" "$D" "setup/setup.sh image"
  ok "the start-up script" "$D" 'ENTRYPOINT \["/usr/local/sbin/dmaos-entrypoint"\]'
  ok "the setup command" "$D" "/usr/local/sbin/dmaos-setup"
  no "no desktop-commander (agents use DMAOS's own MCP server)" "$D" "desktop-commander"
  I=$(cat $SRC/.dockerignore 2>&1)
  for x in "tests/" "docs/" "vscode/" "agent/" "state.json" "board.html" "TASKS.md" "\.git" "__pycache__"; do
    ok "the image leaves out $x" "$I" "^$x"
  done
  ok "... and every other doc but the README" "$I" "^!README.md$"
  ok "agent/.mcp.json points at the compose container" "$(cat $SRC/agent/.mcp.json)" '"dmaos", "dmaos-connect"'
fi

if want entry; then
  echo "== entry: what the board's container does at every start, and the setup command"
  rm -rf $T; mkdir -p $T/code/setup $T/etc
  printf '#!/bin/sh\necho "SETUP $*" >> %s/calls\n' $T > $T/code/setup/setup.sh
  E() { env DMAOS_CONFDIR=$T/etc DMAOS_SETUP=$T/code/setup/setup.sh DMAOS_ENTRY_WAIT=0 sh $SRC/docker/entrypoint.sh 2>&1; }
  out=$(E)
  ok "not set up yet: it says the one command to run" "$out" "docker compose run --rm setup"
  ok "... and starts nothing" "$(cat $T/calls 2>&1)" "No such file"
  : > $T/etc/ready
  E >/dev/null
  ok "set up: it only starts the service (the code is in the image)" "$(cat $T/calls)" "^SETUP start --yes$"
  U() { rm -f $T/calls; env DMAOS_CODE=$T/code sh $SRC/docker/dmaos-setup.sh "$@" 2>&1; cat $T/calls 2>/dev/null; }
  ok "setup: the first install" "$(U)" "SETUP install --yes"
  ok "setup token" "$(U token)" "SETUP git-setup --yes"
  ok "setup owner-id" "$(U owner-id)" "SETUP regen owner --yes"
  ok "setup project without a name" "$(U project)" "usage: .*project NAME"
  ok "anything else: the list of commands" "$(U nonsense)" "unlock  *after a meltdown"
fi

if want clone; then
  echo "== clone: a fresh install's project folder becomes a clone of the repository (from the board's copy)"
  rm -rf $T; mkdir -p $T/etc/git $T/proj
  git init -q --bare $T/remote.git
  git clone -q $T/remote.git $T/seed 2>/dev/null
  (cd $T/seed && git -c user.email=t@t -c user.name=t commit -q --allow-empty -m first && echo hi > a.txt && git add a.txt \
     && git -c user.email=t@t -c user.name=t commit -q -m second && git push -q origin HEAD:main 2>/dev/null)
  git clone -q -b main $T/remote.git $T/copy
  chown -R nobody $T/copy  # as in compose: the board's copy belongs to gitsvc, not to root
  printf 'URL=https://github.com/example/project.git\n' > $T/etc/git/settings
  printf 'PROJECT=%s/proj\nBOARD_OUT=%s/out\nGIT_DIR=%s/copy\nGIT_CONF_DIR=%s/etc/git\n' $T $T $T $T > $T/etc/board.env
  SS() { env DMAOS_CONFDIR=$T/etc sh $SRC/setup/setup.sh "$@" 2>&1 </dev/null; }
  out=$(SS project-clone)
  ok "without --yes it only plans" "$out" "PLAN: clone https://github.com/example/project.git into $T/proj"
  ok "... and clones nothing" "$(ls -A $T/proj | wc -l)" "^0$"
  out=$(SS project-clone --yes)
  ok "with --yes the project folder is a clone" "$(cat $T/proj/a.txt 2>&1)" "^hi$"
  ok "... whose origin is the repository (the R7 guard needs that)" "$(git -C $T/proj remote get-url origin 2>&1)" "^https://github.com/example/project.git$"
  ok "... group dmaos" "$(stat -c %G $T/proj/a.txt)" "^dmaos$"
  ok "... group-writable folders that keep the group" "$(stat -c %A $T/proj)" "^drwxrws"
  ok "the board's copy keeps its owner (files copied, not hard-linked)" "$(stat -c %U $T/copy/a.txt)" "^nobody$"
  ok "no lasting git trust left behind" "$( (git config --global --get-all safe.directory; git config --system --get-all safe.directory) 2>/dev/null | wc -l)" "^0$"
  ok "... and so do the folders inside" "$(stat -c %A $T/proj/.git)" "^drwxrws"
  ok "install's project permissions set the bit the same way (as group dmaos)" "$(sed -n '/^project_perms()/,/^}/p' $SRC/setup/setup.sh)" "setgid_dirs"
  out=$(SS project-clone --yes)
  ok "a second run leaves a clone alone" "$out" "is a clone already"
  rm -rf $T/proj; mkdir -p $T/proj; echo mine > $T/proj/x.txt
  ok "a folder with other files is refused (nothing overwritten)" "$(SS project-clone --yes)" "not empty"
  ok "... and its files stay" "$(cat $T/proj/x.txt)" "^mine$"
  rm -rf $T/proj; mkdir -p $T/proj; rm -f $T/etc/git/settings
  ok "no git set up: refused" "$(SS project-clone --yes)" "git is not set up"
  ok "a failed clone says how to type the token again" "$(sed -n '/^git_clone()/,/^}/p' $SRC/setup/setup.sh)" "docker exec -it dmaos board git setup --owner"
  ok "desktop-commander is optional: no warning unless asked for (agents use the MCP server)" "$(sed -n '/^desktop_commander()/,/^}/p' $SRC/setup/setup.sh)" 'INSTALL_DC = 0 ] && \[ -z "$dc" \] && return 0'
  N=$(sed -n '/^final_notes()/,/^}/p' $SRC/setup/setup.sh)
  ok "the closing notes start agents from the agent folder with claude" "$N" "agent folder"
  ok "... say DMAOS never asks for the AI sign-in" "$N" "never asks for your AI sign-in"
  ok "... use --owner" "$N" "board status --owner"
  no "... no Claude window config blocks any more" "$N" "window A"
  no "... no desktop-commander" "$N" "desktop-commander"
  no "... no manual restart steps for compose" "$N" "After every container restart"
  ok "install writes the container name to board.env" "$(sed -n '/^write_conf()/,/^}/p' $SRC/setup/setup.sh)" 'CONTAINER_NAME=${CONTAINER_NAME:-dmaos}'
fi

echo "$FAILS failed"
[ $FAILS = 0 ]
