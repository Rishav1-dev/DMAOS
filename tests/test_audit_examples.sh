#!/bin/sh
# The examples of the audit: an auditor says run / now / should be, the board runs it itself. What does not come out is
# refused, and a finding is fixed only when "should be" comes out on the new version of main.
#   sh tests/test_audit_examples.sh        (in a throwaway container with git and python3)
set -u
SRC="$(cd "$(dirname "$0")/.." && pwd)"; T=/tmp/board-audit-examples; FAILS=0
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
fix() {  # fix FILE < the new code: one task from claim to push
  id=$($B add "Fix $1" --files "$1" --as owner 2>&1 | grep -o 'T[0-9]*' | head -1)
  $B claim $id --as A1 >/dev/null; cat > $T/proj/$1
  $B submit $id --how "read it" --result done --as A1 >/dev/null; $B test $id --as A2 >/dev/null; $B pass $id --close --as A2 >/dev/null 2>&1; }
cat > /tmp/issue.py <<'X'
import json, sys   # issue.py TITLE FILE CODE [RUN NOW SHOULD_BE]: one issue as JSON
k = ("title", "file", "code", "run", "now", "should_be")
print(json.dumps(dict(zip(k, sys.argv[1:]), severity="high", line=1, problem="It is wrong.", fix="Correct it.")))
X
I() { python3 /tmp/issue.py "$@"; }

echo "== a finished project"
fresh; $B setting phase work --as owner >/dev/null
printf 'def total(price, amount):\n    return price * amount\n\n\ndef first(items):\n    return items[0]\n\n\nKEY = "abc"\n' | fix lib/orders.py
$B audit start --as owner >/dev/null
export AUDIT_WAIT=25
( while [ -d $T ]; do $B audit --as owner >/dev/null 2>&1; sleep 0.3; done ) & LOOP=$!   # in the containers the board's own process does this

echo "== the board runs what an auditor claims"
TOTAL='from lib.orders import total; print(total(12, -5))'
good=$(I "A negative amount gives money back" lib/orders.py "return price * amount" "$TOTAL" "-60" "!ValueError")
crash=$(I "An empty list crashes" lib/orders.py "return items[0]" "from lib.orders import first; print(first([]))" "!IndexError" "None")
tool=$(I "The key is printed" lib/orders.py 'KEY = "abc"' "python3 -c 'import lib.orders as o; print(o.KEY)'" "abc" "nothing")
wrong=$(I "Invented result" lib/orders.py "def total(price, amount):" "from lib.orders import total; print(total(2, 3))" "7" "8")
fine=$(I "Nothing is wrong" lib/orders.py "def first(items):" "from lib.orders import first; print(first([4]))" "!Error" "4")
half=$(I "Half an example" lib/orders.py "def first(items):" "print(1)")
same=$(I "Same twice" lib/orders.py "def first(items):" "print(1)" "1" "1")
quote=$(I "Open quote" lib/orders.py "def first(items):" "python3 -c 'print(1)" "1" "2")
seen=$(I "A key in the code" lib/orders.py 'KEY = "abc"')
out=$(M 3001 'start {"part":1,"of":1}' 'read {"paths":["go.sh","lib/a.py","lib/orders.py"]}' "report {\"issues\":[$good,$crash,$tool,$wrong,$fine,$half,$same,$quote,$seen]}")
ok "the auditor is told how to give an example" "$out" "Give an example wherever you can.*run: Python that prints.*should_be"
ok "one answer for the whole report" "$out" "4 of 9 issues accepted, 3 of them proven"
ok "a result that does not come out is refused, with the real one" "$out" "4. refused: its example came out differently. now, you said: 7 the board got (exit 0): 6"
ok "code that is right already" "$out" "5. refused: it already prints what you say it should"
ok "an example needs all three, and two different results" "$out" "6. an example needs all three.*7. now and should_be are the same"
ok "a command that cannot be read" "$out" "8. refused.*No closing quotation"
out=$($B audit --as owner)
ok "the owner sees which are proven" "$out" "F1 *high *proven *waits for you *A negative amount.*F2 *high *proven *waits for you *An empty list crashes"
ok "... and which were only seen" "$out" "F[0-9]* *high *\(proven\|seen\) *waits for you *\(The key is printed\|A key in the code\).*proven: the board ran the auditor's example\|3 refused"
no "a refused one is not in the list" "$out" "Invented result\|Nothing is wrong\|Open quote"
ok "... but counted" "$out" "refused: their example came out differently"
ok "the proof, in the owner's words" "$($B audit show F1 --as owner)" "PROVEN, run by the board:.*run: *from lib.orders import total.*it printed: -60.*should be: !ValueError"
out=$(M 3001 'start {"part":1,"of":1}' "report {\"issues\":[$(I "Corrected" lib/orders.py "def total(price, amount):" "from lib.orders import total; print(total(2, 3))" "6" "5")]}")
ok "a corrected example is taken" "$out" "1 of 1 issues accepted, 1 of them proven"
$B audit dismiss 4 --as owner >/dev/null 2>&1

echo "== an example cannot do harm"
out=$(M 3002 'start {"part":1,"of":1}' "report {\"issues\":[$(I "Writes" lib/a.py "A = 1" "open('lib/a.py','w').write('A = 2'); print(open('lib/a.py').read())" "A = 2" "A = 1"),$(I "Reads it back" lib/a.py "A = 1" "print(open('lib/a.py').read().strip())" "A = 1" "A = 3")]}")
ok "every example gets a fresh copy" "$out" "2 of 2 issues accepted, 2 of them proven"
ok "the auditors' copy and the project are untouched" "$(cat $T/audit/1/lib/a.py $T/proj/lib/a.py | tr '\n' ' ')" "^A = 1 A = 1 $"
ok "no copies are left behind" "$(sleep 1; ls $T/runs | wc -l)" "^ *[01]$"
kill $LOOP; wait $LOOP 2>/dev/null
out=$(AUDIT_WAIT=1 M 3003 'start {"part":1,"of":1}' "report {\"issues\":[$good]}")
ok "nobody runs it now: the auditor does not wait forever" "$out" "1 examples have not been run yet.*Do not send them again"

echo "== fixed means: what should be comes out"
out=$($B audit accept F1 F2 --as owner 2>&1; $B plan requests --as owner)
ok "the request says when it is fixed" "$out" "F1 (high) lib/orders.py:2.*It is fixed when this comes out: from lib.orders import total.*=> !ValueError"
ok "being fixed" "$($B audit --as owner)" "F1 *high *proven *being fixed (R1)"
python3 -c "import sqlite3; c=sqlite3.connect('$T/db/b.db'); c.execute(\"UPDATE plan_requests SET status='done', plan_ver=2\"); c.commit()"
printf 'def total(price, amount):\n    if amount < 1:\n        raise ValueError("amount must be 1 or more")\n    return price * amount\n\n\ndef first(items):\n    return items[0] if len(items) > 0 else ""\n\n\nKEY = "abc"\n' | fix lib/orders.py
out=$($B audit --as owner)
ok "the new version was tried: one is fixed and proven" "$out" "version 2.*F1 *high *proven *FIXED, proven (R1)"
ok "... the other one was changed, but is still wrong" "$out" "F2 *high *proven *STILL THERE"
ok "... and it says what comes out now" "$($B audit show F2 --as owner)" "should be: None.*version 2: nothing"
printf 'def total(price, amount):\n    return price * amount\n\n\ndef first(items):\n    return items[0] if items else None\n\n\nKEY = "abc"\n' | fix lib/orders.py
out=$($B audit --as owner)
ok "fixed now" "$out" "version 3.*F2 *high *proven *FIXED, proven (R1)"
ok "a fix that got lost again is noticed" "$out" "F1 *high *proven *STILL THERE"

echo "== an example that cannot be run"
cat > /tmp/sandbox.py <<'X2'
import sys; sys.path.insert(0, sys.argv[1])   # sandbox.py SRC down|shaky: the examples, with a sandbox that does not work
import board; board.ext()
import board_audit, board_checks
real, runs = board_checks.execute, []
def execute(cmd, limit, run):
    mine = "len(first" in str(cmd)
    runs.append(mine)
    return (126, "no answer") if sys.argv[2] == "down" or mine and sum(runs) < 3 else real(cmd, limit, run)
board_checks.execute = execute
con = board.connect()
said = [board_audit.check(con) for _ in range(5)]
print("said", said[0], "|", *["%s: %s |" % (f["title"], f.get("proof") or "open") for f in board_audit.ranked(board_audit.state(con))])
X2
export AUDIT_WAIT=0
stuck=$(I "Never runs" lib/a.py "A = 1" "sh -c './lib/a.py'" "1" "2")
next=$(I "Waits behind it" lib/orders.py "def first(items):" "from lib.orders import first; print(len(first(['a'])))" "1" "2")
M 3004 'start {"part":1,"of":1}' "report {\"issues\":[$stuck,$next]}" >/dev/null
out=$(python3 /tmp/sandbox.py "$SRC" down 2>&1)
ok "no sandbox: nothing is decided" "$out" "said False.*Never runs: open |.*Waits behind it: open |"
out=$(python3 /tmp/sandbox.py "$SRC" shaky 2>&1; $B audit --as owner)
ok "it does not stop the ones behind it, and two bad moments decide nothing" "$out" "proven *waits for you *Waits behind it"
ok "the owner is told" "$out" "seen *waits for you *Never runs.*F[0-9]*: its example could not be run"
id=$(printf '%s' "$out" | grep -o 'F[0-9]*: its example' | cut -d: -f1)
ok "... and why" "$($B audit show "$id" --as owner 2>&1)" "Seen in the code, not proven.*Its example could not be run.*lib/a.py.*ermission denied"

echo "== examples and other auditors"
M 3005 'start {"part":1,"of":1}' "report {\"issues\":[$(I "Wrong example" lib/orders.py 'KEY = "abc"' "print(5)" "6" "7"),$(I "With proof" lib/orders.py "return price * amount" "from lib.orders import total; print(total(1, -1))" "-1" "!ValueError")]}" >/dev/null
M 3006 'start {"part":1,"of":1}' "report {\"issues\":[$(I "Seen there" lib/orders.py 'KEY = "abc"'),$(I "Seen by me" lib/orders.py "return price * amount")]}" >/dev/null
out=$($B audit --as owner)
ok "a refused example takes no other auditor's issue with it" "$out" "seen *waits for you *Seen there "
ok "seen by one, proven by another: one finding" "$out" "proven *waits for you *With proof (+1 more)"
no "... not two" "$out" "Seen by me"
id=$(printf '%s' "$out" | grep "With proof" | grep -o 'F[0-9]*' | head -1)
ok "... with what the other one said" "$($B audit show "$id" --as owner)" "found by auditor5 and auditor6.*Problem: It is wrong.*also: Seen by me: It is wrong.*PROVEN"
echo "$FAILS failed"; [ $FAILS = 0 ]
