#!/bin/sh
# The real thing: compose.yaml as you start it, with throwaway names, a small git server in GitHub's place, one agent's
# work from claim to push, and then root inside the board's container trying to get at the token, the code and the switch.
# Runs on the PC (it needs docker) and removes only the containers and volumes named dmaos-throwaway-* that it made.
#   sh tests/test_containers.sh          TOOLS=IMAGE: take the tools from an image that is already here (no download)
set -u
cd "$(dirname "$0")/.." || exit 1
export MSYS_NO_PATHCONV=1 DMAOS_PORT=${DMAOS_PORT:-4798}
TEST_TOKEN="github_pat_test$(date +%s)$$"; export TEST_TOKEN
FAILS=0; KEEP=${KEEP:-0}; W=$(mktemp -d)
set -- -p dmaos-throwaway-real -f compose.yaml -f tests/containers/compose.test.yaml
if [ -n "${TOOLS:-}" ]; then
  printf 'services: { dmaos: { build: { additional_contexts: { tools: "docker-image://%s" } } } }\n' "$TOOLS" > tests/containers/tools.local.yaml
  set -- "$@" -f tests/containers/tools.local.yaml
fi
dc() { docker compose "$@"; }
B=dmaos-throwaway-board
ok() { if printf '%s' "$2" | tr '\n' ' ' | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | tail -12; FAILS=$((FAILS + 1)); fi; }
no() { if printf '%s' "$2" | tr '\n' ' ' | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | tail -12; FAILS=$((FAILS + 1)); else echo "PASS  $1"; fi; }
part() { docker exec -i -e BOARD_OWNER_ID="${CRED:-}" $B python3 - "$1" "$TEST_TOKEN" < tests/containers/inside.py > "$W/part" 2>&1 || echo "FAIL  the part $1 broke off" >> "$W/part"
         cat "$W/part"; FAILS=$((FAILS + $(grep -c '^FAIL' "$W/part"))); }
# the owner at the PC: each answer is typed into a real terminal when its question is there (typist.py)
typed() { cmd=$1; shift; dc "$@" run --rm -T --entrypoint python3 setup -c "$(cat tests/containers/typist.py)" "$(printf '%b' "$ANSWERS")" $cmd 2>/dev/null </dev/null; }
page() { curl -s -m 5 "http://localhost:$DMAOS_PORT$1"; }
until_page() { i=0; while [ $i -lt "$2" ]; do page /api/state | grep -q "$1" && return 0; sleep 1; i=$((i + 1)); done; return 1; }

echo "== start, not set up yet"
dc "$@" down -v --remove-orphans >/dev/null 2>&1
dc "$@" up -d --build > "$W/up" 2>&1 || { tail -20 "$W/up"; exit 1; }
until_page alive 15
ok "the board waits for the setup" "$(docker logs $B 2>&1)" "docker compose run --rm setup"
ok "the dashboard is up already and says so" "$(page /api/state)" '"alive": false, "seen": null'
ok "the setup cannot be done inside the board's container" "$(docker exec $B dmaos-setup 2>&1)" "not from in here"

echo "== the setup, as the owner does it"
ANSWERS="https://git.test/owner/repo.git\nTest Owner\nowner@example.com\nwrong_token_123\n"
ok "a wrong token is noticed at once" "$(typed "" "$@")" "the URL or the token is wrong"
ANSWERS="\n\n\n$TEST_TOKEN\n"
out=$(typed token "$@"); printf '%s' "$out" > "$W/token"
ok "typed again: it works" "$out" "the push container reached GitHub with the token"
ANSWERS=""
out=$(typed "" "$@"); printf '%s' "$out" > "$W/setup"
ok "the setup finishes" "$out" "The board is running. Dashboard"
CRED=$(printf '%s' "$out" | tr -d '\r' | sed 's/\x1b\[[0-9;]*m//g' | grep -A1 'OWNER CREDENTIAL' | tail -1 | tr -d ' ')
ok "the owner credential is the last thing on the screen" "$(printf '%s' "$out" | tail -4)" "$CRED"
no "the token is never shown" "$(cat "$W/token" "$W/setup")" "$TEST_TOKEN"
[ -n "$CRED" ] && docker exec $B board check-walls >/dev/null 2>&1 || { docker exec $B board check-walls 2>&1 | grep FAIL; docker logs $B 2>&1 | tail; echo "the setup did not work: the rest makes no sense"; exit 1; }
ok "check-walls: nothing fails" "$(docker exec $B board check-walls 2>&1)" " 0 failed"

echo "== work, from claim to push"
part work
far() { docker exec dmaos-throwaway-github git -C /far/owner/repo.git "$@" 2>&1; }
ok "it is on GitHub's main, under the owner's name" "$(far log --format='%an %ae %s' main)" "Test Owner owner@example.com.*One"
ok "... with exactly the reviewed file" "$(far show --stat --format= main)" "one.py | 1 +.* 1 file changed"
ok "the push container's log names every push" "$(docker logs dmaos-throwaway-push 2>&1)" "PUSHED project .*one.py"
i=0; while [ $i -lt 10 ] && ! page /api/diff/T1 | grep -q "y = 2"; do sleep 1; i=$((i + 1)); done
ok "the dashboard shows the board" "$(page /api/state)" '"title": "One".*"alive": true'
ok "... and the diff" "$(page /api/diff/T1)" 'y = 2'

echo "== root in the board's container"
part root > "$W/root"; cat "$W/root"; FAILS=$((FAILS + $(grep -c '^FAIL' "$W/root")))
ok "each of the owner's commands says where to do it" "$(cat "$W/root")" "setup token.*setup owner-id.*setup project x.*setup token.*docker compose up -d --build.*setup owner-id.*setup project x"
part socket

echo "== the dashboard's container"
D=dmaos-throwaway-dashboard
ok "it cannot write, not even its own data" "$(docker exec $D sh -c 'touch /var/lib/dmaos-view/x /opt/x; id' 2>&1)" "Read-only.*Read-only.*uid=2100"
ok "its program cannot open a connection (no way to send anything out)" "$(docker exec $D sh -c 'grep Seccomp_filters /proc/[0-9]*/status' 2>&1)" "Seccomp_filters:.[2-9]"
ok "a page may run only its own scripts" "$(curl -s -i -m 5 "http://localhost:$DMAOS_PORT/" | head -12)" "script-src 'self'"
ok "another name for this address is refused" "$(curl -s -m 5 -H 'Host: evil.example' "http://localhost:$DMAOS_PORT/api/state")" "misdirected"
ok "no way out of its folder" "$(curl -s -m 5 --path-as-is "http://localhost:$DMAOS_PORT/../../../etc/passwd")" "not found"

echo "== a break-in, then the owner"
part breakin
until_page '"locked": true' 10
ok "the dashboard shows the lock and the command for the PC" "$(page /api/state)" '"locked": true.*setup unlock'
ANSWERS="WrongWrongWrong00\n"
ok "a wrong credential unlocks nothing" "$(typed unlock "$@")" "REFUSED"
ANSWERS="$CRED\n"
ok "the owner unlocks it from the PC" "$(typed unlock "$@")" "Unlocked.*Pushes run again"
part after
ok "the second task is on GitHub too, and nothing of root's" "$(far log --format=%s main | tr '\n' ';')" "^T2: Two;T1: One;first;$"

echo "== the owner's switch and a new credential, from the PC"
ok "off" "$(typed "meltdown off" "$@")" "Meltdown: off"
sleep 2; ok "... the board knows it, without a lock" "$(docker exec $B board meltdown status 2>&1)" "Meltdown: off. The board is not locked"
ok "on" "$(typed "meltdown on" "$@")" "Meltdown: on"
sleep 2; ok "... and it watches again" "$(docker exec $B board meltdown status 2>&1)" "on, watching"
OLD=$CRED; ANSWERS=""
out=$(typed owner-id "$@")
CRED=$(printf '%s' "$out" | tr -d '\r' | sed 's/\x1b\[[0-9;]*m//g' | grep -A1 'OWNER CREDENTIAL' | tail -1 | tr -d ' ')
sleep 7
ok "a new owner credential works" "$(docker exec -e BOARD_OWNER_ID="$CRED" $B board whoami --as owner 2>&1)" "Verified"
no "... the old one does not" "$(docker exec -e BOARD_OWNER_ID="$OLD" $B board whoami --as owner 2>&1)" "Verified"
ok "... and the board did not take it for a break-in" "$(docker exec $B board meltdown status 2>&1)" "not locked"

echo "== the board stops, the dashboard does not"
part plant
docker stop -t 3 $B >/dev/null; until_page '"alive": false' 25
ok "the page still answers, with the last state, and says that the board stopped" "$(page /api/state)" '"title": "One".*"alive": false, "seen": [0-9]'
docker start $B >/dev/null; until_page '"alive": true' 25
ok "it notices when the board is back" "$(page /api/state)" '"alive": true'
part restarted

echo "== a second project, with its own token"
docker exec dmaos-throwaway-github cp -r /far/owner/repo.git /far/owner/second.git
ANSWERS="https://git.test/owner/second.git\n$TEST_TOKEN\n"
ok "added from the PC" "$(typed "project second" "$@")" "ADDED second"
ok "switched to it" "$(docker exec -e BOARD_OWNER_ID="$CRED" $B board project switch second --owner 2>&1)" "second"
shared() { docker exec $B sh -c "runuser -u agent1 -- sh -c 'umask 002; echo a > /workspace/$1/shared.txt' && runuser -u agent2 -- sh -c 'echo b >> /workspace/$1/shared.txt' && cat /workspace/$1/shared.txt; rm -f /workspace/$1/shared.txt" 2>&1 | tr '\n' ' '; }
ok "a file of one agent there can be changed by the others" "$(shared second)" "^a b $"
docker exec -e BOARD_OWNER_ID="$CRED" $B board project switch project --owner >/dev/null 2>&1
ok "... and in the first project after switching back" "$(shared project)" "^a b $"
ok "... and its token is in the push container only" "$(docker exec $B sh -c "grep -rlF $TEST_TOKEN /var/lib/dmaos-state /workspace /var/lib/dmaos /var/lib/board; echo none" 2>&1)" "^none"
ok "no lock from any of this" "$(docker exec $B board meltdown status 2>&1)" "not locked"

if [ "$KEEP" = 0 ]; then dc "$@" down -v >/dev/null 2>&1; docker image rm dmaos-throwaway-real:local >/dev/null 2>&1; rm -f tests/containers/tools.local.yaml; fi
echo "$FAILS failed"
[ $FAILS = 0 ]
