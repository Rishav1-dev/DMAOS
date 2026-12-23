#!/bin/sh
# The audit phase, the board's side: the owner is asked once, nothing starts without a yes, main goes out as a clean copy,
# the auditors read it, their reports are data that nobody trusts, and every finding is the owner's decision. The real container: test_audit_container.sh
#   sh tests/test_audit_phase.sh        (in a throwaway container with git and python3)
set -u
SRC="$(cd "$(dirname "$0")/.." && pwd)"; T=/tmp/board-audit-phase; FAILS=0
ok() { if printf '%s' "$2" | tr '\n' ' ' | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | tr '\n' ' ' | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
G() { git -c user.name=seed -c user.email=seed@example.test "$@"; }
unset BOARD_GIT BOARD_GIT_LOCAL BOARD_GIT_CONF BOARD_HARDENED BOARD_RUNNER BOARD_PROJECT_NAME
B="python3 $SRC/board.py"
export PYTHONDONTWRITEBYTECODE=1 BOARD_DB=$T/db/b.db BOARD_OUT=$T/o BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt BOARD_AUTO_NEXT=0 \
  BOARD_GIT_LOCAL=1 BOARD_GIT_CONF=$T/conf BOARD_AUDIT_OUT=$T/found BOARD_AUDIT_IN=$T/audit AUDIT_CODE=$T/audit AUDIT_REPORTS=$T/found
fresh() {
  rm -rf $T; mkdir -p $T/runs $T/held $T/gitconf $T/db $T/o $T/audit $T/found; chmod 1777 $T/found
  git init -q --bare -b main $T/remote.git; git init -q -b main $T/seed; mkdir -p $T/seed/lib
  printf 'A = 1\n' > $T/seed/lib/a.py; ln -s /etc/passwd $T/seed/lib/link; printf '#!/bin/sh\n' > $T/seed/go.sh; chmod 755 $T/seed/go.sh
  (cd $T/seed && git add -A && G commit -qm seed && git push -q "$T/remote.git" main)
  git clone -q $T/remote.git $T/copy; git clone -q $T/remote.git $T/proj
  printf 'PROJECT=%s\nGIT_DIR=%s\nGIT_CONF_DIR=%s\nRUNS_DIR=%s\nHELD_DIR=%s\nBOARD_CONFIG=%s\nAUDIT_DIR=%s\n' $T/proj $T/copy $T/gitconf $T/runs $T/held $T/board.config.json $T/audit > $T/conf
  echo '{}' > $T/board.config.json
  printf 'URL=%s\nNAME=Owner Name\nEMAIL=owner@example.test\nBRANCH=main\n' "$T/remote.git" > $T/gitconf/settings; echo not-a-token > $T/gitconf/token
  $B setting phase work --as owner >/dev/null; $B setting claim_unit task --as owner >/dev/null
}
work() {  # work TITLE FILE: one task from claim to push
  id=$($B add "$1" --files "$2" --as owner 2>&1 | grep -o 'T[0-9]*' | head -1)
  $B claim $id --as A1 >/dev/null; mkdir -p $T/proj/$(dirname $2); echo "V = '$1'" > $T/proj/$2
  $B submit $id --how "read it" --result done --as A1 >/dev/null; $B test $id --as A2 >/dev/null; $B pass $id --close --as A2 2>&1
}
events() { python3 -c "import sqlite3,sys; print(' '.join(r[0]+':'+r[1] for r in sqlite3.connect('$T/db/b.db').execute(\"SELECT kind, actor FROM events WHERE kind LIKE 'a%d%' AND kind != 'add' ORDER BY id\")))"; }

echo "== the owner is asked once, after the last module"
fresh
ok "before that: the audit is optional and comes last" "$($B audit --as owner)" "optional and comes after the last module"
$B add "Second" --files lib/c.py --as owner >/dev/null
out=$(work First lib/b.py)
no "one module is still open: no question" "$($B status --as owner) $(events)" "PROCEED WITH OPTIONAL\|all_done"
$B claim T1 --as A1 >/dev/null; echo 'C = 1' > $T/proj/lib/c.py; $B submit T1 --how "read it" --result done --as A1 >/dev/null; $B test T1 --as A2 >/dev/null
out=$($B pass T1 --close --as A2 2>&1)
ok "the last one is in main: the event for the pop-up" "$(events)" "^all_done:A2$"
ok "the owner's status asks" "$($B status --as owner)" "ALL MODULES COMPLETED. PROCEED WITH OPTIONAL AUDIT PHASE?.*Yes: board audit start --owner.*No: *board audit skip --owner"
no "the agents are not bothered with it" "$out $($B status --as A1) $($B inbox --as A1)" "AUDIT PHASE"
ok "agents are told that they are done" "$($B status --as A1)" "NOTHING LEFT FOR YOU"
[ -z "$(ls $T/audit)" ] && echo "PASS  nothing has started by itself" || { echo "FAIL  something started by itself"; FAILS=$((FAILS+1)); }

echo "== only the owner decides"
for x in start skip status "show F1" "accept F1" "dismiss F1"; do ok "an agent cannot: audit $x" "$($B audit $x --as A1 2>&1)" "owner"; done
[ -z "$(ls $T/audit)" ] && echo "PASS  ... checked: nothing started" || { echo "FAIL  an agent started it"; FAILS=$((FAILS+1)); }
ok "the agents' old board audit still works" "$($B audit --minutes 5 --as A1 2>&1)" "No file changed\|file(s) changed"
ok "... without the option too" "$($B audit --as A1 2>&1)" "No file changed\|file(s) changed"

echo "== no"
ok "skipped" "$($B audit skip --as owner)" "NO AUDIT. The board does not ask again"
no "the question is gone" "$($B status --as owner)" "PROCEED WITH"
work Third lib/d.py >/dev/null
no "... also after more work" "$($B status --as owner) $(events)" "PROCEED WITH\|all_done:A2 .*all_done"

cat > /tmp/mcp.py <<'X'
import json, subprocess, sys   # mcp.py TOOL-FILE UID 'tool {json}'...: the calls one after the other in one session
calls = [c.partition(" ") for c in sys.argv[3:]]
lines = [{"id": 0, "method": "tools/list"}] + [{"id": i, "method": "tools/call", "params": {"name": n, "arguments": json.loads(a or "{}")}} for i, (n, _, a) in enumerate(calls, 1)]
p = subprocess.run(["setpriv", "--reuid", sys.argv[2], "--regid", sys.argv[2], "--clear-groups", "python3", "-I", sys.argv[1]],
                   input="".join(json.dumps(x) + "\n" for x in lines), capture_output=True, text=True)
for line in p.stdout.splitlines():
    r = json.loads(line)["result"]
    print("----\n" + ("ERROR " if r.get("isError") else "") + r["content"][0]["text"] if "content" in r else "TOOLS " + " ".join(t["name"] for t in r["tools"]))
print(p.stderr)
X
M() { python3 /tmp/mcp.py "$SRC/audit/auditor.py" "$@" 2>&1; }
issue() { printf '{"title":"%s","severity":"%s","file":"%s","line":%s,"code":"%s","problem":"It is wrong.","fix":"Correct it."}' "$@"; }

echo "== yes"
ok "an auditor who is too early is told so" "$(M 3001 'start {"part":1,"of":1}')" "ERROR there is no code to review yet"
mkdir -p $T/proj/lib; out=$($B audit start --note "look at b first" --as owner 2>&1)
ok "it says what to do on the PC" "$out" "AUDIT, version 1: a clean copy of main ([0-9a-f]\{7\}) is ready, 5 file(s) to review.*docker compose --profile audit up -d --build.*start 3 auditors"
ok "main went out, with every module" "$(cat $T/audit/1/lib/b.py $T/audit/1/lib/c.py $T/audit/1/lib/d.py)" "First.*C = 1.*Third"
ok "everybody can read it, only the board's git user can write it" "$(stat -c '%a' $T/audit/1 $T/audit/1/lib $T/audit/1/lib/a.py $T/audit/1/go.sh $T/audit/current.json | tr '\n' ' ')" "^755 755 644 755 644 $"
no "no git, no board file goes along" "$(ls -A $T/audit/1)" "\.git\|board\|TASKS"
ok "nobody was here: every file is not reviewed" "$($B audit --as owner)" "0 of 5 files.*NOT REVIEWED: go.sh, lib/a.py, lib/b.py, lib/c.py, lib/d.py"

echo "== an auditor's tools"
out=$(M 3001 'start {"part":1,"of":2}' 'read {"paths":["lib/a.py","lib/b.py"]}' 'search {"pattern":"C ="}')
ok "four tools, and no more" "$out" "TOOLS start read search report "
ok "the task, the owner's note, and a part of the files" "$out" "critical (data lost.*The owner says: look at b first.*YOUR FILES, part 1 of 2:.*go.sh (.*OTHER FILES.*lib/d.py"
ok "several files with one call, with line numbers" "$out" "== lib/a.py (1 lines) 1 A = 1 == lib/b.py (1 lines) 1 V = 'First'"
ok "searching" "$out" "lib/c.py:1 C = 1"
no "a link out of the project is not followed" "$out $(M 3001 'start {"part":1,"of":1}' 'read {"paths":["lib/link","../current.json","/etc/passwd"]}')" "root:x:\|\"project\""
parts=$(for i in 1 2 3; do M 3001 "start {\"part\":$i,\"of\":3}" | sed -n '/^YOUR FILES/,/^$/p' | grep lines; done | sort | uniq -c | awk '{print $1}' | tr -d '\n')
ok "three parts: every file once" "$parts" "^11111$"
no "the code cannot be changed" "$(setpriv --reuid 3001 --regid 3001 --clear-groups sh -c "echo x >> $T/audit/1/lib/a.py; echo x > $T/audit/1/new; ls $T/audit/1; cat $T/audit/1/lib/a.py" 2>/dev/null)" "x$\|new"
ok "root is no auditor" "$(python3 -I "$SRC/audit/auditor.py" < /dev/null 2>&1)" "start it as one of the auditors"
ok "read, but no report: still not reviewed, and that is said" "$($B audit --as owner)" "auditor1 has read 2 file(s) and sent NO report yet.*NOT REVIEWED: go.sh, lib/a.py, lib/b.py.*stopped or gave up"

echo "== the report"
out=$(M 3001 'start {"part":1,"of":1}' 'read {"paths":["go.sh","lib/a.py","lib/b.py","lib/c.py"]}' "report {\"issues\":[$(issue "Second is wrong" high lib/c.py 9 "C  =  1"),$(issue "Invented" critical lib/c.py 1 "D = 5"),$(issue "No such file" low lib/zz.py 1 "D = 5"),$(issue "Odd grade" awful lib/a.py 1 "A = 1"),$(issue "First is wrong" critical ./lib/b.py 1 "V = 'First'")]}")
ok "one report with everything; what is not in the code is refused, with the reason" "$out" "2 of 5 issues accepted, 0 of them proven.*2. these lines are not in lib/c.py.*3. there is no file lib/zz.py.*4. severity: critical, high, medium, low"
ok "... and the auditor hears what it has not read" "$out" "not read all of your files.*lib/d.py"
out=$($B audit --as owner)
ok "the owner sees them, the worst first, with the real line" "$out" "auditor1 has read 4 file(s) and sent the report.*4 of 5 files.*NOT REVIEWED: lib/d.py .*F[0-9]* *critical *seen *waits for you *First is wrong *(lib/b.py:1).*F[0-9]* *high *seen *waits for you *Second is wrong *(lib/c.py:1)"
M 3002 'start {"part":1,"of":1}' 'read {"paths":["lib/d.py"]}' "report {\"issues\":[$(issue "Also seen" critical lib/c.py 1 "C = 1"),$(issue "Third" low lib/d.py 1 "V = 'Third'")]}" >/dev/null
out=$($B audit --as owner; $B audit show F1 --as owner)
ok "all files are reviewed" "$out" "5 of 5 files are reviewed"
ok "two auditors, one place: one finding with the higher grade, and with both texts" "$out" "critical *seen *waits for you *Second is wrong.*found by auditor1 and auditor2.*also: Also seen: It is wrong"
M 3003 'start {"part":1,"of":1}' 'report {"issues":[]}' >/dev/null
ok "an empty report is a report" "$($B audit --as owner)" "auditor3 has read 0 file(s) and sent the report"
ok "the owner's status points there" "$($B status --as owner)" "3 audit findings wait for you: board audit --owner"
ok "one finding, with the code" "$($B audit show f2 --as owner)" "F2 CRITICAL: First is wrong.*lib/b.py:1.*| V = 'First'.*Problem: It is wrong.*Fix: Correct it"
for x in "show F1" "accept F1" "dismiss F1"; do ok "an agent cannot: audit $x" "$($B audit $x --as A1 2>&1)" "owner"; done
ok "a finding that is not there" "$($B audit show F9 --as owner 2>&1)" "there is no finding F9"
ok "no finding named" "$($B audit accept --as owner 2>&1)" "say which findings"

echo "== the owner decides"
out=$($B audit accept F1 F2 --as owner 2>&1)
ok "two accepted: one request, so one plan" "$out $($B plan requests --as owner)" "R1 open.*Audit findings.*F1 (critical) lib/c.py:1 Second is wrong.*F2 (critical) lib/b.py:1 First is wrong"
no "... not two" "$out" "R2"
ok "... which an agent gets to plan" "$($B next --as A1 2>&1; $B status --as A1 2>&1)" "OWNER REQUEST R1"
ok "... once" "$($B audit accept 1 --as owner 2>&1)" "F1: being fixed (R1) already"
ok "a whole grade" "$($B audit dismiss low --as owner 2>&1; $B audit --as owner)" "DISMISSED: F3 Third.*F3 *low *seen *dismissed"
python3 -c "import sqlite3; c=sqlite3.connect('$T/db/b.db'); c.execute(\"UPDATE plan_requests SET status='done', plan_ver=2\"); c.commit()"
work Repair lib/b.py >/dev/null
ok "everything is in main again: the audit gets the new version by itself" "$(cat $T/audit/2/lib/b.py) $(events)" "Repair.*audit_again:A2$"
out=$($B audit --as owner)
ok "the reported lines are gone" "$out" "version 2.*F2 *critical *seen *changed (R1)"
ok "... and what was accepted but is still there is loud" "$out $($B status --as owner)" "F1 *critical *seen *STILL THERE.*1 audit finding waits for you"
ok "only the changed file has to be reviewed again" "$out" "4 of 5 files.*NOT REVIEWED: lib/b.py "
ok "... and only that one is given out" "$(M 3001 'start {"part":1,"of":1}' | sed -n '/^YOUR FILES/,/^$/p')" "YOUR FILES, part 1 of 1: lib/b.py (1 lines) *$"
ok "... or all of them again" "$($B audit start --all --as owner)" "version 3.*5 file(s) to review"
ok "only the last two copies of main are kept" "$(ls $T/audit | tr '\n' ' ')" "^2 3 current.json $"

echo "== reports are data from another container, not trusted"
n=3; bad() { printf '%s' "$1" > $T/found/$n-auditor4.json; chown 3004 $T/found/$n-auditor4.json; $B audit --as owner 2>&1; }
for x in '' '[]' '{"n":3,"read":7,"reports":"x","findings":{"a":1}}' '{"read":[1,null,"../x"],"reports":true,"findings":[1,null,{"severity":"high"},{"severity":["x"],"file":"lib/a.py"},{"severity":"high","file":["x"]}]}' "$(python3 -c 'print("["*100000)')"; do
  ok "nonsense: $(printf '%s' "$x" | cut -c1-40)" "$(bad "$x")" "AUDIT, version 3"; done
out=$(bad '{"read":["lib/a.py"],"reports":1,"findings":[{"severity":"high","file":"lib/a.py","line":1,"code":"A = 1","title":"\u001b[31mred\nline","problem":"p","fix":""},{"severity":"high","file":"lib/a.py","line":1,"code":"not there","title":"lie","problem":"p","fix":""}]}')
ok "control characters never reach the owner's screen" "$out" "waits for you *\[31mred line"
no "... and a quote that is not in the code is dropped, whatever the container said" "$out" "lie"
printf '{"read":["lib/c.py"],"reports":1,"findings":[]}' > $T/found/3-auditor5.json
no "a file that another user wrote in an auditor's name does not count" "$($B audit --as owner)" "auditor5"
ln -s $T/conf $T/found/3-auditor6.json; no "a link is not followed" "$($B audit --as owner)" "auditor6"

echo "== around it"
M 3001 'start {"part":1,"of":1}' 'read {"paths":["lib/a.py","lib/c.py"]}' 'report {"issues":[]}' >/dev/null
ok "right after a report, --all still gives out every file" "$($B audit start --all --as owner; $B audit --as owner)" "version 4.*5 file(s) to review.*0 of 5 files"
ok "... to the auditors too" "$(M 3001 'start {"part":1,"of":1}' 'read {"paths":["lib/a.py"]}' 'report {"issues":[]}' | sed -n '/^YOUR FILES/,/^$/p'; $B audit --as owner)" "lib/a.py.*lib/c.py.*1 of 5 files"
ok "... and a normal start after it only what is left" "$($B audit start --as owner)" "version 5.*4 file(s) to review"
ok "no" "$($B audit skip --as owner)" "stop auditors.*NO AUDIT"
sed -i '/AUDIT_DIR/d' $T/conf
ok "without the compose setup the owner is told what is missing" "$($B audit start --as owner 2>&1)" "needs DMAOS started from compose.yaml"
ok "the owner commands are in the help" "$($B help --owner)" "board audit start|skip --owner.*board audit show|accept|dismiss F1 F2 --owner"
cat > /tmp/parts.py <<'X'
import sys; sys.path.insert(0, sys.argv[1])
import board_audit_code as c
fs = {"%02d/f%d.py" % (d, i): "x\n" * (5 + d * i) for d in range(12) for i in range(9)}
good = all(sorted(p for k in range(1, n + 1) for p in c.share(fs, k, n)) == sorted(fs) for n in range(1, 10))
size = [sum(fs[p].count("\n") for p in c.share(fs, k, 4)) for k in range(1, 5)]
print("PASS  parts are complete and about equal" if good and max(size) < 1.3 * min(size) else "FAIL  parts %s" % size)
t = "a = 1\nif x:\n    y = 2\n\n    z = 3\na = 1\n"
print("PASS  quotes are found, spaces and empty lines aside" if [c.find(t, "y = 2\nz  = 3"), c.find(t, "a = 1", 6), c.find(t, "a = 1", 1), c.find(t, "q = 1"), c.find(t, "}")] == [3, 6, 1, 0, 0] else "FAIL  quotes")
X
out=$(python3 /tmp/parts.py "$SRC" 2>&1); echo "$out"
case "$out" in *FAIL*|*rror*) FAILS=$((FAILS + 1));; esac
echo "== a file counts when the report comes after it"
fresh; $B audit start --as owner >/dev/null   # two files: go.sh and lib/a.py
ALL='read {"paths":["go.sh","lib/a.py"]}'; ONE='start {"part":1,"of":1}'; NONE='report {"issues":[]}'
given() { M "$1" "$ONE" | sed -n '/^YOUR FILES/,/^$/p'; }
M 3001 "$ONE" "$NONE" "$ALL" >/dev/null
ok "read after the report: not reviewed" "$($B audit --as owner)" "0 of 2 files.*NOT REVIEWED: go.sh, lib/a.py"
out=$(M 3001 "$ONE" "$NONE")
ok "started again, an empty report: what the one before had read is not in it" "$out $($B audit --as owner)" "They count as not reviewed: go.sh, lib/a.py.*0 of 2 files"
bad4() { printf '%s' "$1" > $T/found/1-auditor4.json; chown 3004 $T/found/1-auditor4.json; $B audit --as owner 2>&1; }
for x in '7' '{"go.sh":1}' '[1,null,"../x",["go.sh"],{"a":1}]' '"go.sh"'; do
  ok "nonsense about what was reported: $x" "$(bad4 "{\"read\":[\"go.sh\"],\"reports\":1,\"reported\":$x,\"findings\":[]}")" "AUDIT, version 1.*0 of 2 files"; done

echo "== going on gives out only what is left"
M 3001 "$ONE" 'read {"paths":["go.sh"]}' "$NONE" >/dev/null
$B audit start --as owner >/dev/null   # nobody has looked at that report before
ok "a new start knows every report" "$(given 3002)" "YOUR FILES, part 1 of 1: lib/a.py (1 lines) *$"
ok "the advice begins with the new start" "$($B audit --as owner)" "1 of 2 files.*Go on: board audit start --owner, then docker compose --profile audit up -d --build, then in audit/agent: start 3 auditors"

echo "== two issues on one line"
A() { issue "$1" "$2" lib/a.py 1 "A = 1"; }
M 3001 "$ONE" "report {\"issues\":[$(A "SQL injection" high),$(A "Never closed" medium)]}" >/dev/null
ok "one auditor, two issues: two findings" "$($B audit --as owner)" "F1 *high *seen *waits for you *SQL injection .*F2 *medium *seen *waits for you *Never closed "
$B audit dismiss F1 F2 --as owner >/dev/null
M 3002 "$ONE" "report {\"issues\":[$(A "Password in the log" critical)]}" >/dev/null
ok "a dismissed finding takes no new one in" "$($B audit --as owner)" "F3 *critical *seen *waits for you *Password in the log "
M 3003 "$ONE" "report {\"issues\":[$(A "Other words" high)]}" >/dev/null
out=$($B audit --as owner; $B audit show F3 --as owner)
ok "another auditor: one finding, and nothing of it is lost" "$out" "Password in the log (+1 more).*found by auditor2 and auditor3.*Problem: It is wrong.*also: Other words: It is wrong"
no "... not two" "$out" "F4 "
ok "... the agent who plans the fix gets both" "$($B audit accept F3 --as owner; $B plan requests --as owner)" "Password in the log.*Also: Other words"
M 3004 "$ONE" "report {\"issues\":[$(A "Later" low)]}" >/dev/null
ok "an accepted finding takes no new one in" "$($B audit --as owner)" "F4 *low *seen *waits for you *Later "
echo "$FAILS failed"; [ $FAILS = 0 ]
