#!/bin/sh
# The audit phase for real: a board in its containers, the owner's yes, the auditors' container and what it cannot do,
# a report (scripted, no AI), and the finding on the board and the dashboard.
# Runs on the PC (it needs docker) and removes only the containers and volumes named $TEST_NAME-* that it made.
#   sh tests/test_audit_container.sh     TOOLS=IMAGE: take the tools from an image that is already here   KEEP=1: leave it running
set -u
cd "$(dirname "$0")/.." || exit 1
export MSYS_NO_PATHCONV=1 DMAOS_PORT=${DMAOS_PORT:-4796} TEST_NAME=${TEST_NAME:-dmaos-throwaway-au}
TEST_TOKEN="github_pat_test$(date +%s)$$"; export TEST_TOKEN
FAILS=0; W=$(mktemp -d); N=$TEST_NAME; B=$N-board; LOCAL=tests/containers/tools.$N.yaml
set -- -p $N -f compose.yaml -f tests/containers/compose.test.yaml
if [ -n "${TOOLS:-}" ]; then
  printf 'services: { dmaos: { build: { additional_contexts: { tools: "docker-image://%s" } } } }\n' "$TOOLS" > $LOCAL
  set -- "$@" -f $LOCAL; export AUDIT_BASE=${AUDIT_BASE:-$TOOLS}
fi
dc() { docker compose "$@"; }
ok() { if printf '%s' "$2" | tr '\n' ' ' | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | tail -${4:-14}; FAILS=$((FAILS + 1)); fi; }
no() { if printf '%s' "$2" | tr '\n' ' ' | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | tail -14; FAILS=$((FAILS + 1)); else echo "PASS  $1"; fi; }
typed() { cmd=$1; shift; dc "$@" run --rm -T --entrypoint python3 setup -c "$(cat tests/containers/typist.py)" "$(printf '%b' "$ANSWERS")" $cmd 2>/dev/null </dev/null; }
O() { docker exec -e BOARD_OWNER_ID="$CRED" $B board "$@" --owner 2>&1; }
A() { u=$1; shift; docker exec $B runuser -u $u -- env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/home/$u board "$@" 2>&1; }
page() { curl -s -m 5 "http://localhost:$DMAOS_PORT/api/state"; }
task() {  # task TITLE FILE < the file: one module from claim to push
  finish "$(O add "$1" --files "$2" --approved | grep -o 'T[0-9]*' | head -1)" "$2"; }
finish() {  # finish ID FILE < the file
  id=$1; A agent1 claim $id > "$W/claim"; docker exec -i -u agent1 $B sh -c "mkdir -p \$(dirname /workspace/project/$2); umask 002; cat > /workspace/project/$2" ; A agent1 submit $id --result done --changed $2 --how "read it" > "$W/submit"
  A agent2 test $id > "$W/test"; A agent2 pass $id --close --example "print(1) => 1"; }
visit() {  # visit UID 'TOOL {JSON}'...: one auditor's session
  u=$1; shift; i=0; : > "$W/ask"
  for c in "$@"; do i=$((i + 1)); printf '{"id":%d,"method":"tools/call","params":{"name":"%s","arguments":%s}}\n' $i "${c%% *}" "${c#* }" >> "$W/ask"; done
  docker exec -i -u $u $N-auditors python3 -I /opt/audit/auditor.py < "$W/ask" 2>&1 | sed 's/\\n/\n/g; s/\\"/"/g'; }

echo "== a board with a finished project"
dc "$@" --profile audit down -v -t 1 --remove-orphans >/dev/null 2>&1
dc "$@" up -d --build > "$W/up" 2>&1 || { tail -20 "$W/up"; exit 1; }
[ "$(docker ps -a --format '{{.Names}}' | grep -c "^$N-auditors")" = 0 ] && echo "PASS  docker compose up starts no container of the audit" || { echo "FAIL  the audit started by itself"; FAILS=$((FAILS + 1)); }
i=0; while [ $i -lt 30 ] && ! docker exec $N-github git -C /far/owner/repo.git rev-parse main >/dev/null 2>&1; do sleep 0.5; i=$((i + 1)); done
ANSWERS="https://git.test/owner/repo.git\nTest Owner\nowner@example.com\n$TEST_TOKEN\n"
CRED=$(typed "" "$@" | tr -d '\r' | sed 's/\x1b\[[0-9;]*m//g' | grep -A1 'OWNER CREDENTIAL' | tail -1 | tr -d ' ')
[ -n "$CRED" ] || { echo "FAIL  the setup did not work"; docker logs $B 2>&1 | tail; exit 1; }
O setting phase work >/dev/null; O setting claim_unit task >/dev/null
out=$(printf 'def total(prices):\n    return sum(prices) / 0\n' | task "Totals" shop/total.py)
ok "the last module is in main" "$out" "PUSHED"
ok "the owner is asked" "$(O status)" "ALL MODULES COMPLETED. PROCEED WITH OPTIONAL AUDIT PHASE?"
sleep 2; ok "... on the dashboard too" "$(page)" '"kind": *"all_done".*"audit": *{"ask": *"ALL MODULES COMPLETED'
ok "an agent cannot start it" "$(A agent1 audit start; docker exec $B ls /var/lib/dmaos-audit)" "not how it is called.*minutes N\]$"
ok "the owner can" "$(O audit start)" "AUDIT, version 1: a clean copy of main"
dc "$@" --profile audit up -d --build > "$W/up2" 2>&1 || tail -20 "$W/up2"

echo "== what the auditors' container cannot do"
ok "no network, read-only, no rights, no root" "$(docker inspect -f '{{.HostConfig.NetworkMode}} {{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}} {{.HostConfig.CapAdd}} {{.Config.User}} {{.HostConfig.SecurityOpt}}' $N-auditors)" "^none true \[ALL\] \[\] 65534:65534 \[no-new-privileges"
IN='cd /code/1/shop && cat total.py; echo x >> total.py; echo x > new.py; touch /opt/audit/x /x; ls /code/1/shop; for a in 1.1.1.1 192.168.65.254 172.17.0.1; do python3 -c "import socket; socket.create_connection((\"$a\", 80), 3)" 2>&1 | tail -1; done; ls /etc/dmaos /var/lib/board /workspace/project /opt/dmaos /var/run/docker.sock'
for u in 3001 0; do out=$(docker exec -u $u $N-auditors sh -c "$IN" 2>&1)
  ok "uid $u reads the code" "$out" "return sum(prices) / 0"
  no "... and cannot change it" "$out" "new.py$\|^new.py\|x$"
  ok "... nothing else is writable, and there is no way out" "$out" "Read-only file system.*nreachable.*nreachable.*nreachable"
  ok "... nothing of the board is there" "$(printf '%s' "$out" | grep -c "No such file")" "^5$"; done

echo "== the review"
out=$(visit 3001 'start {"part":1,"of":1}' 'read {"paths":["shop/total.py","README.md"]}' 'report {"issues":[{"title":"Every total fails","severity":"critical","file":"shop/total.py","line":2,"code":"return sum(prices) / 0","problem":"It divides by zero.","fix":"Return the sum.","run":"from shop.total import total; print(total([1, 2]))","now":"!ZeroDivisionError","should_be":"3"}]}')
ok "an auditor reads and reports" "$out" "YOUR FILES, part 1 of 1:.*shop/total.py (2 lines).*1 of 1 issues accepted, 1 of them proven"
ok "nobody can write another one's report" "$(docker exec -u 3002 $N-auditors sh -c 'echo x > /reports/1-auditor1.json; rm -f /reports/1-auditor1.json; ls /reports' 2>&1)" "ermission denied.*not permitted.*1-auditor1.json"
sleep 2; ok "the finding is on the dashboard, before anybody asked" "$(page)" '"findings": *\[{"id": *1, *"title": *"Every total fails", *"severity": *"critical", *"at": *"shop/total.py:2", *"proven": *true'
ok "... and on the board" "$(O audit)" "auditor1 has read [0-9]* file(s) and sent the report.*F1 *critical *proven *waits for you *Every total fails"
ok "accepted" "$(O audit accept F1)" "REQUEST R1 recorded"
ok "an agent gets it as the owner's request" "$(A agent1 status)" "OWNER REQUEST R1: Audit findings"
printf 'project: Shop | estimate: 1 minute\nmodule A: Shop | folders: shop/\n--TA1: Return the sum | files: shop/total.py | size: S\n' | docker exec -i -u agent1 $B sh -c 'cat > /workspace/project/fix-plan.txt'
A agent1 plan submit /workspace/project/fix-plan.txt > "$W/plan"; docker exec $B rm /workspace/project/fix-plan.txt
v=$(O plan show | grep -o 'v[0-9]*' | head -1 | tr -d v)
ok "the owner approves the plan for it" "$(cat "$W/plan"; O plan approve --version "$v")" "APPROVED"
ok "built, reviewed and pushed like any work" "$(printf 'def total(prices):\n    return sum(prices)\n' | finish TA1 shop/total.py)" "PUSHED"
ok "the audit has the new version by itself, and ran the example again: fixed" "$(O audit)" "version 2.*NOT REVIEWED: shop/total.py.*F1 *critical *proven *FIXED, proven (R1)"
ok "the auditors' container sees the new version, and only the changed file is left" "$(visit 3002 'start {"part":1,"of":1}' | sed -n '/YOUR FILES/,/OTHER/p')" "part 1 of 1: shop/total.py (2 lines) *\(OTHER\|$\)"
ok "no lock from any of this" "$(docker exec $B board meltdown status 2>&1)" "not locked"

if [ "${KEEP:-0}" = 0 ]; then dc "$@" --profile audit down -v -t 1 >/dev/null 2>&1; docker image rm $N-real:local $N-auditors:local >/dev/null 2>&1; rm -f $LOCAL; fi
echo "$FAILS failed"; [ $FAILS = 0 ]
