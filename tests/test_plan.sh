#!/bin/sh
# Tests for the planning phase (board_project.py): naming, the plan file parser and validator, the phase gate,
# board plan submit/show/reject/approve, additions, owner footers. Throwaway boards under /tmp only.
#   sh tests/test_plan.sh
set -u
export BOARD_CLAIM_UNIT=task  # this suite tests single tasks; module claims have their own (test_module_work.sh ...)
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-plan-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR
fresh() {
  rm -rf $T; mkdir -p $T/proj/src/auth $T/proj/src/cart $T/out $T/db
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
}
# PY 'python code using p (board_project)'
PY() { python3 -c "import sys, json; sys.path.insert(0, '$SRC'); import board_project as p
$1" 2>&1; }
PV() { $B plan show --as owner | sed -n 's/^PLAN v\([0-9]*\) from.*/\1/p'; }
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); c.execute(sys.argv[1]); c.commit()" "$1"; }

echo "== naming"
ok "letters 1 26 27 28 52 53 702" "$(PY 'print(*[p.module_letters(n) for n in (1, 26, 27, 28, 52, 53, 702)])')" "^A Z AA BA ZA AB ZZ$"
ok "numbers invert letters" "$(PY 'print(p.module_number("BA"), p.module_number("ZA"), p.module_number("A1"), p.module_number(""))')" "^28 52 0 0$"
ok "every number round-trips" "$(PY 'print(all(p.module_number(p.module_letters(n)) == n for n in range(1, 800)))')" "^True$"
ok "task parts" "$(PY 'print(p.task_parts("TAA12"), p.task_parts("T5"), p.task_parts("TA0"))')" "^('AA', 12) None None$"
fresh
$B add "Login" --files src/auth/login.py --as owner >/dev/null
sql "UPDATE tasks SET id='TA1'"
ok "compact claim line keeps TA1" "$($B claim TA1 --as A1)" 'Claimed TA1 "Login"'

echo "== parser"
# PYF 'code' args...: python with board_project as p and board as core
PYF() { c=$1; shift; python3 -c "import sys, json; sys.path.insert(0, '$SRC'); import board as core, board_project as p; p.core = core
$c" "$@" 2>&1; }
parsef() { PYF "plan, errs = p.parse(open(sys.argv[1], encoding='utf-8', newline='').read())
print('\n'.join(errs) if errs else 'OK ' + json.dumps(plan, sort_keys=True))" "$1"; }
P=/tmp/board-plan-samples; rm -rf $P; mkdir -p $P  # outside $T: fresh() deletes $T
cat > $P/good.plan <<'EOF'
# comments and blank lines are ignored

project: Shop app | estimate: about 30 hours for 2 agents
module A: Auth | folders: src/auth/ | about: login, logout, sessions
--TA1: Login form | files: src/auth/login.py | size: M | about: form posts to /login, errors shown inline
----check: python3 -m pytest tests/test_login.py
----check manual: the error message is readable on mobile
--TA2: Logout | files: src/auth/logout.py | needs: TA1 | size: S
module B: Cart | folders: src/cart/
--TB1: Cart model | files: src/cart/model.py | needs: TA1 | size: L
EOF
out=$(parsef $P/good.plan)
ok "the sample plan parses" "$out" "^OK "
ok "it has the tasks in order" "$(PYF 'plan, e = p.parse(open(sys.argv[1]).read()); print([t["id"] for m in plan["modules"] for t in m["tasks"]])' $P/good.plan)" "\['TA1', 'TA2', 'TB1'\]"
ok "fields land where they belong" "$(PYF 'plan, e = p.parse(open(sys.argv[1]).read()); m = plan["modules"][0]; t = m["tasks"][0]; print(plan["project"], "|", plan["estimate"], "|", m["letters"], m["title"], m["folders"], m["about"], "|", t["files"], t["size"], t["needs"], m["tasks"][1]["needs"], t["about"])' $P/good.plan)" "^Shop app | about 30 hours for 2 agents | A Auth \['src/auth/'\] login, logout, sessions | \['src/auth/login.py'\] M \[\] \['TA1'\] form posts to /login, errors shown inline$"
ok "checks: automatic and manual" "$(PYF 'plan, e = p.parse(open(sys.argv[1]).read()); print(plan["modules"][0]["tasks"][0]["checks"])' $P/good.plan)" "\[{'cmd': 'python3 -m pytest tests/test_login.py', 'text': 'python3 -m pytest tests/test_login.py'}, {'cmd': '', 'text': 'the error message is readable on mobile'}\]"

bad() {  # bad NAME EXPECTED BODY (printf format)
  printf "$3" > $P/bad.plan; ok "error: $1" "$(parsef $P/bad.plan)" "$2"; }
bad "project must come first" "^line 1: the project: line must come first, once" 'module A: X | folders: a/\nproject: P\n'
bad "only one project line" "^line 2: the project: line must come first, once" 'project: P\nproject: Q\n'
bad "task before any module" "^line 2: a task must come after a module line" 'project: P\n--TA1: x | files: a/x | size: S\n'
bad "check before any task" "^line 3: a check must come after a task line" 'project: P\nmodule A: X | folders: a/\n----check: ls\n'
bad "unreadable line" "^line 3: cannot read this line" 'project: P\nmodule A: X | folders: a/\nhello world\n'
bad "unknown field" "^line 3: unknown field 'colour'" 'project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S | colour: red\n'
bad "missing files" "^line 3: missing files" 'project: P\nmodule A: X | folders: a/\n--TA1: x | size: S\n'
bad "missing size" "^line 3: missing size" 'project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x\n'
bad "missing folders" "^line 2: missing folders" 'project: P\nmodule A: X\n'
bad "missing title" "^line 3: missing title" 'project: P\nmodule A: X | folders: a/\n--TA1: | files: a/x | size: S\n'
bad "bad size" "^line 3: size must be S, M or L" 'project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: XL\n'
bad "module out of order" "^line 2: module B comes before module A" 'project: P\nmodule B: X | folders: b/\n'
bad "task out of order" "^line 4: TA3 comes before TA2" 'project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S\n--TA3: y | files: a/y | size: S\n'
bad "task under the wrong module" "^line 3: TB1 belongs to module B, not A" 'project: P\nmodule A: X | folders: a/\n--TB1: x | files: a/x | size: S\n'
bad "folder with .." "^line 2: folder ../x must be relative, without .." 'project: P\nmodule A: X | folders: ../x\n'
bad "absolute folder" "^line 2: folder /etc must be relative, without .." 'project: P\nmodule A: X | folders: /etc\n'
long=$(python3 -c "print('x' * 301)")
bad "title too long" "^line 3: text longer than 300 characters" "$(printf 'project: P\nmodule A: X | folders: a/\n--TA1: %s | files: a/x | size: S\n' "$long")"
printf 'project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S\n--TA3: y | files: a/y | size: S\n----check: ls\nnonsense\n' > $P/many.plan
ok "every problem is reported at once" "$(parsef $P/many.plan | wc -l | tr -d ' ')" "^2$"

echo "== parser: inputs people will really send"
python3 -c "import sys; s = open(sys.argv[1]).read().replace(' | ', ' |\t').replace('\n', '  \r\n'); open(sys.argv[2], 'w', newline='').write(s)" $P/good.plan $P/crlf.plan
ok "Windows line endings, tabs and trailing spaces parse" "$(parsef $P/crlf.plan)" "^OK "
ok "Windows line endings, tabs and trailing spaces parse the same" "$(parsef $P/crlf.plan)" "^$(parsef $P/good.plan | sed 's/[][\\.*^$]/\\&/g')$"
printf 'PROJECT: p\nmodule a: auth | Folders: src/auth/\n--ta1: login | FILES: src/auth/l.py | Size: m\n' > $P/lower.plan
ok "lower-case IDs and field names are accepted" "$(PYF 'plan, e = p.parse(open(sys.argv[1]).read()); print(e, plan["modules"][0]["letters"], plan["modules"][0]["tasks"][0]["id"], plan["modules"][0]["tasks"][0]["size"])' $P/lower.plan)" "^\[\] A TA1 M$"
printf 'project: p\nmodule A: x | folders: a/\n--TA1: y | files: a/y | size: S\n----check: grep x a.py | wc -l\n' > $P/pipe.plan
ok "a | inside a check command stays in the command" "$(PYF 'plan, e = p.parse(open(sys.argv[1]).read()); print(plan["modules"][0]["tasks"][0]["checks"][0]["cmd"])' $P/pipe.plan)" "^grep x a.py | wc -l$"

echo "== reading the plan file"
fresh
readf() { PYF "
try:
    print('READ ' + p.read_plan_file(sys.argv[1], sys.argv[2])[:20])
except core.Refuse as e:
    print('REFUSED: %s' % e)" "$1" "$T/proj"; }
echo "SECRET-MARKER-123" > /tmp/board-plan-outside.txt
cp $P/good.plan $T/proj/plan.txt 2>/dev/null || { mkdir -p $P; }
cat > $T/proj/plan.txt <<'EOF'
project: P
EOF
ok "a file inside the project is read (relative path)" "$(readf plan.txt)" "^READ project: P"
ok "an absolute path inside the project is read" "$(readf $T/proj/plan.txt)" "^READ project: P"
out=$(readf /tmp/board-plan-outside.txt)
ok "a file outside the project is refused" "$out" "the plan file must be inside the project folder"
no "... and its content is not echoed" "$out" "SECRET-MARKER"
ln -s /tmp/board-plan-outside.txt $T/proj/link.plan
out=$(readf link.plan)
ok "a link pointing outside is refused" "$out" "the plan file must be inside the project folder"
no "... and its content is not echoed" "$out" "SECRET-MARKER"
ok "../ out of the project is refused" "$(readf ../db/b.db)" "the plan file must be inside the project folder"
ok "a folder is not a plan file" "$(readf src)" "the plan file is not a regular file"
python3 -c "open('$T/proj/big.plan', 'w').write('x' * (2 * 1024 * 1024 + 1))"
ok "a file over 2 MB is refused" "$(readf big.plan)" "the plan file is larger than 2 MB"
python3 -c "open('$T/proj/bin.plan', 'wb').write(b'project: P\x00\xff\xfe SECRET-MARKER')"
out=$(readf bin.plan)
ok "a binary file is refused" "$out" "the plan file is not text"
no "... and its content is not echoed" "$out" "SECRET-MARKER"

echo "== validation"
# checkp FILE [addition]: errors from check_text on the current board, or [] when clean
checkp() { python3 -c "import sys; sys.path.insert(0, '$SRC'); import board as core, board_extra as extra; extra.core = core
v3 = extra.v3(); import board_project as p; p.core, p.v3 = core, v3
con = core.connect(); plan, errs = p.check_text(con, open(sys.argv[1]).read(), sys.argv[2] == 'add')
print('\n'.join(errs) if errs else '[]')" "$1" "${2:-new}" 2>&1; }
newboard() { fresh; $B status --as owner >/dev/null 2>&1; }
V=$T/v.plan
vplan() { printf "$1" > $V; }
newboard
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\nmodule B: Cart | folders: src/cart/\n--TB1: b | files: src/cart/b.py | needs: TA1 | size: M\n'
ok "a clean two-module plan has no problems" "$(checkp $V)" "^\[\]$"
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\nmodule B: Admin | folders: src/auth/admin/\n--TB1: b | files: src/auth/admin/b.py | size: S\n'
ok "nested folders overlap" "$(checkp $V)" "^line 4: folder src/auth/admin/ overlaps module A's folder src/auth/"
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/cart/x.py | size: S\n'
ok "a file outside its module" "$(checkp $V)" "^line 3: src/cart/x.py is outside module A's folders"
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | needs: TZ9 | size: S\n'
ok "an unknown need" "$(checkp $V)" "^line 3: TA1 needs TZ9, which does not exist"
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | needs: TA2 | size: S\n--TA2: b | files: src/auth/b.py | needs: TA1 | size: S\n'
ok "a dependency loop is named" "$(checkp $V)" "^dependency loop: TA1 -> TA2 -> TA1$"
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\n--TA2: b | files: src/auth/b.py | size: S\nmodule B: Cart | folders: src/cart/\n--TB1: c | files: src/cart/c.py | size: S\n'
sql "INSERT INTO settings(key, value) VALUES('plan_max_modules', '1')"
ok "module limit" "$(checkp $V)" "too many modules: 2 (limit 1)"
sql "UPDATE settings SET value='9' WHERE key='plan_max_modules'"
sql "INSERT INTO settings(key, value) VALUES('plan_max_module_tasks', '1')"
ok "tasks-per-module limit" "$(checkp $V)" "module A has too many tasks: 2 (limit 1)"
sql "UPDATE settings SET value='9' WHERE key='plan_max_module_tasks'"
sql "INSERT INTO settings(key, value) VALUES('plan_max_tasks', '2')"
ok "task limit" "$(checkp $V)" "too many tasks: 3 (limit 2)"
newboard
$B add "old work" --files x.py --as owner >/dev/null
vplan 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\n'
ok "a new project plan on a board that has work is refused" "$(checkp $V)" "the board already has work: submit this as an addition in the work phase"

echo "== validation: additions"
newboard
$B module add A --paths src/auth/ --as owner >/dev/null
$B add "a1" --files src/auth/a1.py --module A --as owner >/dev/null; sql "UPDATE tasks SET id='TA1' WHERE id='T1'"
$B add "a2" --files src/auth/a2.py --module A --needs TA1 --as owner >/dev/null; sql "UPDATE tasks SET id='TA2' WHERE id='T2'"
vplan 'project: P\nmodule A\n--TA3: a3 | files: src/auth/a3.py | needs: TA2 | size: S\nmodule B: Cart | folders: src/cart/\n--TB1: b | files: src/cart/b.py | needs: TA1 | size: M\n'
ok "an addition continuing A and adding B is clean" "$(checkp $V add)" "^\[\]$"
vplan 'project: P\nmodule A: Auth again | folders: src/x/\n'
ok "a titled existing module is refused" "$(checkp $V add)" "^line 2: module A already exists (use a bare 'module A' line to add tasks)"
vplan 'project: P\nmodule Q\n--TQ1: q | files: q.py | size: S\n'
ok "a bare unknown module is refused" "$(checkp $V add)" "^line 2: module Q does not exist yet"
vplan 'project: P\nmodule A\n--TA4: a4 | files: src/auth/a4.py | size: S\n'
ok "an addition must continue the numbering" "$(checkp $V add)" "^line 3: TA4 comes before TA3"
vplan 'project: P\nmodule C: Skip | folders: src/c/\n'
ok "an addition must continue the lettering" "$(checkp $V add)" "^line 2: module C comes before module B"
vplan 'project: P\nmodule A\n--TA3: a3 | files: src/cart/z.py | size: S\n'
ok "an addition's files stay inside the board's folders" "$(checkp $V add)" "^line 3: src/cart/z.py is outside module A's folders"
vplan 'project: P\nmodule B: Under A | folders: src/auth/b/\n'
ok "an addition's folders cannot overlap the board's" "$(checkp $V add)" "^line 2: folder src/auth/b/ overlaps module A's folder src/auth"

echo "== phase and gate"
fresh
ok "a fresh board is in planning" "$($B setting phase)" "^phase = planning$"
ok "the first agent becomes the planner" "$($B status --as A1)" "^PLANNING: you are the planner. Ask the owner what the project is, how big, its parts. Then write the plan file (format: board plan format) and run board plan submit PATH.$"
ok "the planner is told again on every command" "$($B whoami --as A1)" "^PLANNING: you are the planner"
ok "another agent is told who is planning" "$($B status --as A2)" "^A1 is planning the project with the owner; run board wait$"
out=$($B claim TA1 --as A2)
ok "work commands are refused in planning" "$out" "REFUSED: the board is in planning (A1 is planning with the owner): run board wait"
ok "the planner's work commands are refused too" "$($B add "x" --files a.py --as A1)" "REFUSED: the board is in planning"
no "allowed commands still work in planning" "$($B whoami --as A2)" "REFUSED"
ok "the owner can switch the phase" "$($B setting phase work --as owner)" "^phase = work$"
no "in the work phase nobody is gated" "$($B status --as A2)" "is planning"
ok "an agent cannot switch the phase" "$($B setting phase planning --as A2)" "owner-only"
ok "only planning or work are phases" "$($B setting phase later --as owner)" "REFUSED"
$B setting phase planning --as owner >/dev/null
ok "back in planning the planner is remembered" "$($B status --as A2)" "^A1 is planning"
$B setting phase work --as owner >/dev/null
fresh
$B add "old work" --files a.py --as owner >/dev/null
ok "a board that starts with the owner's tasks is in work" "$($B setting phase)" "^phase = work$"
no "and shows no planning banner" "$($B status --as A1)" "PLANNING"

echo "== plan flow"
fresh
$B status --as A1 >/dev/null
ok "plan format prints the format with the example" "$($B plan format --as A1)" "module A: Auth | folders: src/auth/"
printf 'project: Shop app\nmodule A: Auth | folders: src/auth/\n--TA1: Login | files: src/cart/x.py | size: S\n--TA3: y | files: src/auth/y.py | size: S\n' > $T/proj/plan.txt
out=$($B plan submit plan.txt --as A1)
ok "a plan with problems is not accepted, with the count" "$out" "^PLAN NOT ACCEPTED: 2 problems$"
ok "... and each problem with its line" "$out" "^line 4: TA3 comes before TA2$"
ok "nothing is stored for a refused plan" "$($B plan show --as owner)" "^No plan is waiting.$"
ok "only the planner submits in planning" "$($B plan submit plan.txt --as A2)" "only the planner (A1) submits the plan"
out=$($B plan submit /tmp/board-plan-outside.txt --as A1)
ok "a plan outside the project is refused" "$out" "the plan file must be inside the project folder"
no "... without showing its content" "$out" "SECRET-MARKER"
cp $P/good.plan $T/proj/plan.txt
out=$($B plan submit plan.txt --as A1)
ok "a clean plan gets the summary" "$out" '^PLAN v1 from A1: "Shop app", 2 modules, 3 tasks, 2 draft checks$'
ok "... with both estimates" "$out" "^  planner's estimate: about 30 hours for 2 agents | board's estimate: about .* \(h\|min\) for 2 agents$"
ok "... a line per module" "$out" "^  A Auth (src/auth/) 2 tasks, needs nothing outside A$"
ok "... cross-module needs named" "$out" "^  B Cart (src/cart/) 1 tasks, needs A$"
ok "... the distinct check commands, each in full on its own line" "$out" "^  automatic check commands (1 distinct):$"
ok "... the command itself" "$out" "^    python3 -m pytest tests/test_login.py$"
ok "... and the planner is told what to say to the owner" "$out" "^Tell the owner: board plan show --owner$"
ok "the planner's banner says it waits for the owner" "$($B status --as A1)" "^PLAN v1 is waiting for the owner. Tell the owner: board plan show --owner$"
ok "plan show is owner-only" "$($B plan show --as A1)" "owner-only"
out=$($B plan show --as owner)
ok "the owner sees the summary" "$out" '^PLAN v1 from A1'
ok "... ending with the approve line" "$out" "^To approve:                 board plan approve --version 1 --owner$"
ok "... the approve-with-checks line" "$out" "^To approve with its checks: board plan approve --version 1 --with-checks --owner$"
ok "... and the reject line" "$out" '^To reject:                  board plan reject --version 1 --owner --reason "what is wrong"$'
ok "rejecting needs a reason" "$($B plan reject --as owner)" 'a reason is required: --reason "what is wrong"'
ok "an agent cannot reject" "$($B plan reject --as A2 --reason x)" "owner-only"
ok "the owner rejects with a reason" "$($B plan reject --version $(PV) --as owner --reason 'B needs a payment task')" "^PLAN v1 rejected. The planner sees your reason on its next board command.$"
ok "the planner gets the reason first" "$($B status --as A1 | head -1)" "^PLAN REJECTED by the owner: B needs a payment task. Fix the file and run board plan submit PATH again.$"
no "... only once" "$($B status --as A1)" "PLAN REJECTED"
printf -- '--TB2: Payment | files: src/cart/pay.py | needs: TB1 | size: M\n' >> $T/proj/plan.txt
out=$($B plan submit plan.txt --as A1)
ok "the resubmitted summary leads with what changed" "$out" "^  changed since v1 (rejected): B +1 tasks$"
$B plan submit plan.txt --as A1 >/dev/null
ok "a newer submit supersedes the waiting one" "$($B plan show --as owner)" "^PLAN v3 from A1"
ok "the superseded version is marked" "$(python3 -c "import sqlite3; print(sqlite3.connect('$T/db/b.db').execute('SELECT status FROM plans WHERE ver=2').fetchone()[0])")" "^superseded$"
$B wait --as A2 --timeout 40 > $T/wait.txt 2>&1 &
WPID=$!
sleep 3
ok "an agent waiting in planning is still waiting" "$(kill -0 $WPID 2>/dev/null && echo waiting)" "^waiting$"
out=$($B plan approve --as A1)
ok "an agent cannot approve" "$out" "owner-only"
ok "approve needs the version that was read" "$($B plan approve --as owner)" "name the plan version you read: board plan approve --version 3"
ok "a stale version is refused" "$($B plan approve --version 2 --as owner)" "the plan waiting now is v3, not v2"
ok "reject needs the version too" "$($B plan reject --as owner --reason x)" "name the plan version you read: board plan reject --version 3"
out=$($B plan approve --version $(PV) --as owner)
ok "approve creates everything" "$out" "^PLAN v3 APPROVED: 2 modules and 4 tasks created, 2 checks left as drafts: THEY WILL NOT RUN (--with-checks approves them too). The board is in the work phase.$"
wait $WPID
ok "the waiting agent woke up with work" "$(cat $T/wait.txt)" "T[AB][0-9]"
ok "the phase is work" "$($B setting phase)" "^phase = work$"
out=$($B module list)
ok "module A has its folder" "$out" "^A  paths src/auth"
ok "module B has its folder" "$out" "^B  paths src/cart"
ok "the brief carries the about text" "$($B brief TA1 --as owner)" "form posts to /login"
ok "checks are drafts" "$($B check list TA1 --as owner)" "DRAFT"
ok "needs were kept" "$($B show TB2 --as owner)" "TB1"
ok "sizes were kept" "$(python3 -c "import sqlite3; print(sqlite3.connect('$T/db/b.db').execute(\"SELECT size FROM tasks WHERE id='TB1'\").fetchone()[0])")" "^L$"
ok "nothing is left waiting" "$($B plan show --as owner)" "^No plan is waiting.$"
fresh
$B status --as A1 >/dev/null
cp $P/good.plan $T/proj/plan.txt
$B plan submit plan.txt --as A1 >/dev/null
ok "approve --with-checks approves the checks" "$($B plan approve --version $(PV) --with-checks --as owner)" "2 checks approved"
no "... so none is a draft" "$($B check list TA1 --as owner)" "DRAFT"
fresh
$B status --as A1 >/dev/null
ok "the owner can release the planner" "$($B plan release --as owner)" "^Planning released: the next agent to use the board becomes the planner.$"
ok "the next agent becomes the planner" "$($B status --as A2)" "^PLANNING: you are the planner"

echo "== additions"
fresh
$B status --as A1 >/dev/null
cp $P/good.plan $T/proj/plan.txt
$B plan submit plan.txt --as A1 >/dev/null
$B plan approve --version $(PV) --as owner >/dev/null
printf 'project: More\nmodule A\n--TA3: Reset password | files: src/auth/reset.py | needs: TA1 | size: S\nmodule C: Orders | folders: src/orders/\n--TC1: Orders | files: src/orders/o.py | needs: TB1 | size: M\n' > $T/proj/add.txt
out=$($B plan submit add.txt --as A2)
ok "any agent submits an addition in the work phase" "$out" '^PLAN v2 from A2: "More", 2 modules, 2 tasks, 0 draft checks (an addition to the running board)$'
ok "the existing module is shown as an addition" "$out" "^  A (existing) + 1 tasks, needs nothing outside A$"
ok "the owner rejects the addition" "$($B plan reject --version $(PV) --as owner --reason 'C is out of scope')" "^PLAN v2 rejected"
ok "the rejected addition reaches its author in the work phase" "$($B status --as A2)" "^PLAN REJECTED by the owner: C is out of scope."
$B plan submit add.txt --as A2 >/dev/null
ok "an approved addition adds exactly its modules and tasks" "$($B plan approve --version $(PV) --as owner)" "^PLAN v3 APPROVED: 1 modules and 2 tasks created, 0 checks left as drafts. The board is in the work phase.$"
ok "the new task is on the board" "$($B show TA3 --as owner)" "Reset password"
ok "the new module is on the board" "$($B module list)" "^C  paths src/orders"
printf 'project: More\nmodule A\n--TA5: x | files: src/auth/x.py | size: S\n' > $T/proj/add2.txt
ok "an addition must continue the module's numbering" "$($B plan submit add2.txt --as A2)" "^line 3: TA5 comes before TA4$"
printf 'project: More\nmodule A\n--TA4: Needs TA3 | files: src/auth/n.py | needs: TA3 | size: S\n' > $T/proj/add3.txt
$B plan submit add3.txt --as A2 >/dev/null
$B remove TA3 --as owner >/dev/null
out=$($B plan approve --version $(PV) --as owner)
ok "an addition is checked again when it is approved" "$out" "TA4 needs TA3, which does not exist"
ok "... and nothing is created" "$out" "nothing was created"
ok "... TA4 is not on the board" "$($B show TA4 --as owner 2>&1)" "REFUSED"
fresh
$B setting phase work --as owner >/dev/null
$B module add A --paths src/auth/ --as owner >/dev/null
ok "board add --module A names the task TA1" "$($B add "Extra" --files src/auth/x.py --module A --as owner)" "^ADDED TA1 "
ok "the next one is TA2" "$($B add "Extra 2" --files src/auth/y.py --module A --as owner)" "^ADDED TA2 "
ok "the renamed task keeps its module" "$(python3 -c "import sqlite3; print(sqlite3.connect('$T/db/b.db').execute(\"SELECT module FROM tasks WHERE id='TA2'\").fetchone()[0])")" "^A$"
ok "board add without a module keeps the old T<n> names" "$($B add "Loose" --files z.py --as owner)" "^ADDED T[0-9][0-9]* "
$B module add M1 --paths lib/ --as owner >/dev/null
ok "a module with an old-style name keeps T<n> too" "$($B add "Old" --files lib/o.py --module M1 --as owner)" "^ADDED T[0-9][0-9]* "

echo "== owner footer, sizes, prompt"
fresh
$B status --as A1 >/dev/null
cp $P/good.plan $T/proj/plan.txt
$B plan submit plan.txt --as A1 >/dev/null
ok "a waiting plan is in the owner's status" "$($B status --as owner)" "^PLAN v1 is waiting: board plan show --owner$"
$B plan approve --version $(PV) --with-checks --as owner >/dev/null
no "a board with nothing to decide shows no footer" "$($B status --as owner)" "To approve"
$B add "Idea" --files src/auth/idea.py --as A2 >/dev/null
out=$($B status --as owner)
ok "proposed tasks are listed" "$out" "^Proposed tasks: T[A-Z]*[0-9]*$"
ok "... with the approve line" "$out" "^  To approve: board approve T[A-Z]*[0-9]* --owner$"
ok "... and the reject line" "$out" "^  To reject:  board remove T[A-Z]*[0-9]* --owner$"
$B check add TA2 "logout clears the session" --cmd "true" --as A1 >/dev/null
out=$($B status --as owner)
ok "draft checks are counted" "$out" "^Draft checks waiting: 1 (tasks TA2)$"
ok "... with the approve line" "$out" "^  To approve: board check approve TA2 1 --owner$"
ok "... and the reject line" "$out" "^  To reject:  board check remove TA2 1 --owner$"
python3 -c "import sqlite3, time, json; c = sqlite3.connect('$T/db/b.db'); c.execute('INSERT INTO events(ts, actor, kind, task, detail) VALUES(?,?,?,?,?)', (time.time(), 'board', 'auth_flag', '', json.dumps({'os_user': 'agent9', 'count': 3, 'window_min': 10}))); c.commit()"
out=$($B status --as owner)
ok "flagged failed ID checks are counted" "$out" "^Failed ID checks flagged: 1$"
ok "... with where to review them" "$out" "^  To review: board admin failures (root, Exec tab)$"
ok "... and how to cut an agent off" "$out" "^  To cut an agent off: sh /opt/dmaos/setup/setup.sh regen NAME --yes$"
no "agents never see the owner footer" "$($B status --as A2)" "To approve"
ok "a planned L task is 4 units" "$($B estimate TB1 --as owner)" "TB1 .* 4.0 units"
ok "a planned M task is 2 units" "$($B estimate TA1 --as owner)" "TA1 .* 2.0 units"
ok "the balance plan says how to leave it" "$($B balance --agents A1,A2 --as owner)" "^To leave it as it is: do nothing$"
ok "the worker prompt explains planning" "$($B prompt --as A1)" "If the board says PLANNING, follow it: interview the owner, write the plan (board plan format), board plan submit PATH."

echo "== review fixes"
fresh
$B admin init >/dev/null 2>&1
$B admin enroll A1 --user agent1 --file $T/a1.id >/dev/null
HA1="env BOARD_HARDENED=1 BOARD_PEER_USER=agent1 BOARD_PRESENTED_ID=$(cat $T/a1.id)"
printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\n--TA2: b | files: src/auth/b.py | size: S\n----check: true\n' > $T/proj/p.txt
out=$($HA1 $B plan submit p.txt)
ok "hardened mode: the planner's line for the owner keeps --owner" "$out" "^Tell the owner: board plan show --owner$"
no "hardened mode: agents' own hints still drop --as" "$($HA1 $B prompt)" "--as A1"
$B plan approve --version $(PV) --as owner >/dev/null
$B remove TA2 --as owner >/dev/null
printf 'project: P\nmodule A\n--TA2: again | files: src/auth/c.py | size: S\n----check: true\n' > $T/proj/q.txt
ok "a removed task's ID is never reused by a plan" "$($HA1 $B plan submit q.txt)" "^line 3: TA2 comes before TA3$"
ok "... nor by board add --module" "$($B add "Again" --files src/auth/d.py --module A --as owner)" "^ADDED TA3 "

echo "== owner requests and amendments (2026-12-08)"
unset BOARD_HARDENED BOARD_PEER_USER BOARD_PRESENTED_ID
fresh
$B status --as A1 >/dev/null
cp $P/good.plan $T/proj/plan.txt
$B plan submit plan.txt --as A1 >/dev/null
$B plan approve --version $(PV) --as owner >/dev/null
q() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print(*c.execute(sys.argv[1]).fetchone(), sep=' | ')" "$1"; }
ok "board help --owner lists plan request" "$($B help --owner)" "board plan request \"TEXT\" --owner"
ok "an agent cannot file a request" "$($B plan request 'x' --as A2 2>&1)" "REFUSED"
ok "the owner files a request" "$($B plan request 'Add orders; the cart waits for them' --as owner)" "^REQUEST R1 recorded"
ok "it is listed as open" "$($B plan requests --as owner)" "^R1 open .*Add orders"
out=$($B status --as A2)
no "another agent is not given the active planner's request" "$out" "OWNER REQUEST"
ok "... but hears of it in plain words" "$out" "the owner filed request R1: Add orders"
ok "the planner gets it on its next command" "$($B status --as A1)" "^OWNER REQUEST R1: Add orders; the cart waits for them"
sql "UPDATE agents SET last_seen=0 WHERE name='A1'"
ok "an inactive planner's request goes to the next agent" "$($B status --as A2)" "^OWNER REQUEST R1"
printf 'project: Orders\nmodule B widen: src/orders/\n--TB1 edit: | needs: TA1, TB2 | about: waits for orders now\n--TA2 drop: logout moves to the auth service\nmodule B\n--TB2: Orders | files: src/orders/o.py | size: M\n' > $T/proj/amend.txt
out=$($B plan submit amend.txt --as A2)
ok "the amendment is tied to the request" "$out" "(an addition to the running board, for request R1)$"
ok "the summary shows the edit" "$out" "^  edits TB1: needs, about$"
ok "... the drop" "$out" "^  drops TA2: logout moves to the auth service$"
ok "... and the wider folders" "$out" "^  widens B: + src/orders/$"
no "nobody is told to plan it while it waits for the owner" "$($B status --as A3)" "OWNER REQUEST"
$B plan reject --version $(PV) --as owner --reason 'keep logout' >/dev/null
ok "a rejected amendment leaves the request open" "$($B plan requests --as owner)" "^R1 open"
out=$($B status --as A2)
ok "its author hears the reason" "$out" "PLAN REJECTED by the owner: keep logout"
ok "... and still has the request" "$out" "OWNER REQUEST R1"
$B plan submit amend.txt --as A2 >/dev/null
out=$($B plan approve --version $(PV) --as owner)
ok "approving applies it" "$out" "^Also: edited TB1, dropped TA2, widened B\.$"
ok "TB1 has its new needs and brief" "$(q "SELECT needs, brief FROM tasks WHERE id='TB1'")" '^\["TA1", "TB2"\] | waits for orders now$'
ok "TA2 is gone" "$(q "SELECT COUNT(*) FROM tasks WHERE id='TA2'")" "^0$"
ok "module B has the new folder" "$(q "SELECT paths FROM modules WHERE name='B'")" "src/orders"
ok "the request is done" "$($B plan requests --as owner)" "^R1 done"
no "and nobody is asked again" "$($B status --as A2)" "OWNER REQUEST"
$B claim TA1 --as A1 >/dev/null
printf 'project: x\n--TA1 edit: | about: y\n' > $T/proj/e1.txt
ok "a started task cannot be edited" "$($B plan submit e1.txt --as A2)" "^line 2: TA1 is claimed; only tasks nobody has started can be edited or dropped$"
printf 'project: x\n--TB2 drop: not needed\n' > $T/proj/e2.txt
ok "a task others need cannot be dropped" "$($B plan submit e2.txt --as A2)" "^line 2: TB1 still needs TB2 (edit its needs in this plan)$"
printf 'project: x\n--TB2 drop: not needed\n--TB1 edit: | needs: TA1\n' > $T/proj/e3.txt
ok "... unless the same plan edits that need away" "$($B plan submit e3.txt --as A2)" "^PLAN v4 from A2"
$B plan reject --version $(PV) --as owner --reason no >/dev/null
printf 'project: x\n--TZ9 edit: | about: y\n--TB1 edit:\nmodule B widen: src/auth/x/\n' > $T/proj/e4.txt
out=$($B plan submit e4.txt --as A2)
ok "an edit of a missing task is refused" "$out" "^line 2: TZ9 does not exist$"
ok "an edit that changes nothing is refused" "$out" "^line 3: an edit line changes nothing$"
ok "a widened folder cannot overlap another module" "$out" "^line 4: folder src/auth/x/ overlaps module A's folder src/auth"
printf 'project: x\n--TB1 edit: needs: TA1 | about: z\n' > $T/proj/e5.txt
out=$($B plan submit e5.txt --as A2)
ok "an edit line that starts with a field: a field, not a new title (2026-12-09)" "$out" "^  edits TB1: needs, about$"
$B plan reject --version $(PV) --as owner --reason no >/dev/null
ok "edit lines only change a running board" "$(checkp $T/proj/e3.txt)" "only change a running board"
sql "UPDATE tasks SET status='claimed', owner='A1'"
sql "UPDATE agents SET last_seen=0 WHERE name='A1'"
(sleep 2; $B plan request 'Later idea' --as owner >/dev/null) &
ok "a waiting agent wakes for a new request" "$($B wait --as A2 --timeout 8)" "OWNER REQUEST R2: Later idea"
wait

echo "== the owner's spec (2026-12-08)"
fresh
ok "a new board has no spec" "$($B plan spec --as A1)" "^No spec yet"
ok "an agent cannot set the spec" "$($B plan spec 'x' --as A1 2>&1)" "REFUSED"
ok "the owner sets it inline" "$($B plan spec 'An indie dungeon game; v1 only' --as owner)" "^SPEC saved"
ok "any agent reads it" "$($B plan spec --as A2)" "An indie dungeon game; v1 only"
out=$($B status --as A1)
ok "the planner is told to plan from it" "$out" "The owner's spec: board plan spec"
ok "... and sees the whole spec without running a command" "$out" "An indie dungeon game; v1 only"
ok "... and its news says so in plain words" "$out" "the owner set the spec ([0-9]* characters)"
no "... once" "$($B status --as A1)" "An indie dungeon game"
$B plan release --as owner >/dev/null
$B plan spec --as A3 >/dev/null
no "reading the spec does not make an agent the planner" "$($B status --as A2)" "A3 is planning"
printf '# Spec\nline two\n' > $T/proj/SPEC.md
ok "the owner sets it from a project file" "$($B plan spec --file SPEC.md --as owner)" "^SPEC saved"
ok "... and the whole file is kept" "$($B plan spec --as A1)" "line two"
ok "a file outside the project is refused" "$($B plan spec --file /etc/passwd --as owner 2>&1)" "inside the project"
printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\n' > $T/proj/p.txt
$B plan release --as owner >/dev/null
$B plan submit p.txt --as A1 >/dev/null
ok "plan show names the spec next to the plan" "$($B plan show --as owner)" "^  spec: [0-9]* characters"
ok "board help --owner lists plan spec" "$($B help --owner)" "board plan spec"
ok "a mistyped command gets the closest one" "$($B checkwalls 2>&1)" "did you mean: board check-walls?"
ok "a mistyped action too" "$($B plan aprove 2>&1)" "did you mean: board plan approve?"
no "nothing close: no guess" "$($B zqxv 2>&1)" "did you mean"

echo

echo "== benchmark run 1 fixes (2026-12-08)"
fresh
$B plan spec 'Spec for the bench fixes' --as owner >/dev/null
$B review-status --as A2 >/dev/null 2>&1
$B prompt --as A2 >/dev/null 2>&1
$B review-status --as A1 >/dev/null 2>&1
$B prompt --as A1 >/dev/null 2>&1
out=$($B status --as A1)
ok "the MCP server's own calls do not use up the spec display" "$out" "Spec for the bench fixes"
ok "... nor elect a planner (the first agent to act is the planner)" "$out" "^PLANNING: you are the planner"
printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: S\n--TA2: b | files: src/auth/b.py | size: S\n' > $T/proj/p.txt
$B plan submit p.txt --as A1 >/dev/null
out=$($B plan show --as owner)
ok "a small plan's board estimate is in minutes, not 0.0 h" "$out" "board's estimate: about [0-9]* min for"
sql "INSERT INTO identities(name, num, label, id_hash) VALUES('A1', 1, 'a', 'h1'), ('A2', 2, 'b', 'h2'), ('A3', 3, 'c', 'h3')"
ok "the estimate counts the board's agents" "$($B plan show --as owner)" "board's estimate: .* for 3 agents"
$B plan approve --version $(PV) --as owner >/dev/null
sql "UPDATE tasks SET status='done'"
$B plan request 'Add logout' --as owner >/dev/null
out=$($B status --as A2)
no "an open owner request: no agent is told to stop" "$out" "and stop"
ok "... it is told to wait" "$out" "board wait"
$B status --as A1 >/dev/null
printf 'project: P\nmodule A\n--TA3: logout | files: src/auth/c.py | size: S\n' > $T/proj/add.txt
$B plan submit add.txt --as A1 >/dev/null
ok "a plan addition waiting for the owner" "$($B plan show --as owner)" "an addition to the running board"
out=$($B status --as A3)
no "... no agent is told to stop" "$out" "and stop"
ok "... it is told to wait" "$out" "board wait"
$B plan approve --version $(PV) --as owner >/dev/null
sql "UPDATE tasks SET status='done'"
ok "once everything is done and planned, agents are told to stop" "$($B status --as A2)" "and stop"

echo "== per-task spec and module-sized tasks (2026-12-17)"
fresh
$B plan spec 'Rule A: HP starts at 30. Rule B: gold is never negative. Rule C: the shop sells 5 items.' --as owner >/dev/null
cat > $T/proj/s.txt <<'PLAN'
project: P
module A: Auth | folders: src/auth/
--TA1: hp | files: src/auth/a.py | size: L
----spec: Rule A: HP starts at 30.
----spec: Rule B: gold is never negative.
--TA2: shop | files: src/auth/b.py | size: L
PLAN
ok "spec lines are read into the task" "$(parsef $T/proj/s.txt)" '"spec": "Rule A: HP starts at 30.\\nRule B: gold is never negative."'
printf 'project: P\nmodule A: Auth | folders: src/auth/\n----spec: orphan\n--TA1: a | files: src/auth/a.py | size: L\n' > $T/proj/s2.txt
ok "a spec line before any task is an error" "$(parsef $T/proj/s2.txt)" "line 3: a spec line must come after a task line"
python3 -c "print('project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: L\n----spec: ' + 'x' * 4100)" > $T/proj/s3.txt
ok "a task's spec has a size cap" "$(parsef $T/proj/s3.txt)" "spec text longer than 4000 characters"
ok "the format explains spec lines" "$($B plan format --as owner)" "----spec: TEXT"
ok "... and asks for module-sized tasks" "$($B plan format --as owner)" "module-sized"
$B status --as A1 >/dev/null
$B plan submit s.txt --as A1 >/dev/null
out=$($B plan show --as owner)
ok "plan show names tasks without spec lines" "$out" "NOTE: 1 of 2 tasks have no ----spec lines (TA2)"
no "a plan of L tasks gets no small-task note" "$out" "are size S or M"
$B plan approve --version $(PV) --as owner >/dev/null
out=$($B claim TA1 --as A2)
ok "the task brief carries its spec part" "$out" "Rule B: gold is never negative"
no "... and not the rest of the spec" "$out" "Rule C"
out=$($B plan spec --as A2)
ok "an agent on a task reads its own spec part" "$out" "Rule A: HP starts at 30"
no "... not the whole spec" "$out" "Rule C"
ok "... and is told how to read the whole spec" "$out" "board plan spec --full"
ok "--full prints the whole spec" "$($B plan spec --full --as A2)" "Rule C"
ok "the owner always reads the whole spec" "$($B plan spec --as owner)" "Rule C"
ok "an agent without a spec part reads the whole spec" "$($B plan spec --as A3)" "Rule C"
echo "== fewer turns: the reviewer gets the spec part, counts go into checks (2026-12-17, bench run 9)"
mkdir -p $T/proj/src/auth; printf 'HP = 30\n' > $T/proj/src/auth/a.py
$B submit TA1 --how "x" --result "y" --as A2 >/dev/null 2>&1
$B claim TA2 --as A2 >/dev/null 2>&1; printf 'SHOP = 5\n' > $T/proj/src/auth/b.py
$B submit TA2 --how "x" --result "y" --as A2 >/dev/null 2>&1
out=$($B test A --as A3 2>&1)
ok "the review sheet carries the reviewed task's spec part" "$out" "Rule A: HP starts at 30"
no "... and not the rest of the spec" "$out" "Rule C"
fresh
{ echo 'project: P'; echo 'module A: Auth | folders: src/auth/'; for i in 1 2 3 4 5 6 7; do echo "--TA$i: t$i | files: src/auth/f$i.py | size: S"; done; } > $T/proj/small.txt
$B status --as A1 >/dev/null
$B plan submit small.txt --as A1 >/dev/null
ok "a plan of many small tasks gets a note" "$($B plan show --as owner)" "NOTE: 7 of 7 tasks are size S or M"
no "... no spec-line note when no spec is set" "$($B plan show --as owner)" "no ----spec lines"
echo "== module claims: a module is claimed, built and reviewed as one piece (2026-12-17, bench run 10)"
fresh; mkdir -p $T/proj/src/pay
unset BOARD_CLAIM_UNIT
ok "claim_unit is module unless the owner sets it" "$($B setting claim_unit --as owner)" "^claim_unit = module$"
$B add "old work" --files src/pay/old.py --as owner >/dev/null; sql "DELETE FROM settings"
ok "a board that had tasks before the update keeps task claims" "$($B setting claim_unit --as owner)" "^claim_unit = task$"
ok "... and the owner can still switch" "$($B setting claim_unit module --as owner; $B setting claim_unit --as owner)" "^claim_unit = module$"
fresh; $B add "new work" --files src/pay/new.py --as owner >/dev/null
ok "a new board stays with modules after its first task" "$($B setting claim_unit --as owner)" "^claim_unit = module$"
ok "... and what goes with them is on" "$(for k in early_start review_example fresh_review review_again; do $B setting $k --as owner; done | grep -c ' = on$')" "^4$"
export BOARD_CLAIM_UNIT=task
fresh; mkdir -p $T/proj/src/pay
ok "an agent cannot set it" "$($B setting claim_unit module --as A1 2>&1)" "REFUSED"
ok "the owner sets claim_unit module" "$($B setting claim_unit module --as owner)" "^claim_unit = module$"
$B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
ok "only module or task" "$($B setting claim_unit file --as owner 2>&1)" "claim_unit module|task"
$B setting early_start off --as owner >/dev/null  # this part tests modules that wait for their needs
ok "the format says a module is one piece" "$($B plan format --as A1)" "claimed, built and reviewed as one piece"
cat > $T/proj/m.txt <<'PLAN'
project: Shop
module A: Core | folders: src/auth/
--TA1: models | files: src/auth/m.py | size: M | about: the data model
----spec: Rule A: HP starts at 30.
----check: test -f src/auth/m.py
--TA2: store | files: src/auth/s.py | needs: TA1 | size: M | about: saves models
----check: test -f src/auth/s.py
module B: Cart | folders: src/cart/
--TB1: cart | files: src/cart/c.py | needs: TA2 | size: M
----spec: Rule B: gold is never negative.
--TB2: totals | files: src/cart/t.py | needs: TB1 | size: S
module C: Pay | folders: src/pay/
--TC1: pay | files: src/pay/p.py | size: M
PLAN
$B status --as A1 >/dev/null
out=$($B plan submit m.txt --as A1)
ok "the summary counts one task per module" "$out" '^PLAN v1 from A1: "Shop", 3 modules, 3 tasks, 2 draft checks$'
ok "... and says why" "$out" "each module is claimed, built and reviewed as one piece (5 planned tasks)"
ok "... a module that needs another says so" "$out" "^  B Cart (src/cart/) 1 tasks, needs A$"
ok "approve creates one task per module" "$($B plan approve --version $(PV) --as owner)" "^PLAN v1 APPROVED: 3 modules and 3 tasks created, 2 checks left as drafts"
row() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print(*c.execute(sys.argv[1]).fetchone(), sep=' | ')" "$1"; }
ok "the module task holds every file of the module" "$(row "SELECT id, files, needs FROM tasks WHERE id='TA1'")" '^TA1 | \["src/auth/m.py", "src/auth/s.py"\] | \[\]$'
ok "a need on another module's task becomes a need on that module" "$(row "SELECT needs FROM tasks WHERE id='TB1'")" '^\["TA1"\]$'
ok "the module keeps every check of its tasks" "$(row "SELECT COUNT(*) FROM checks WHERE task='TA1'")" "^2$"
ok "... and the spec parts of its tasks" "$(row "SELECT spec FROM tasks WHERE id='TB1'")" "Rule B: gold is never negative"
ok "the waiting module cannot be claimed" "$($B claim TB1 --as A2 2>&1)" "TB1 has to wait: it needs TA1"
ok "an independent module can, at the same time" "$($B claim TC1 --as A2)" 'Claimed TC1'
out=$($B claim TA1 --as A1)
ok "claiming a module holds all its files" "$out" "src/auth/m.py, src/auth/s.py"
ok "... and its brief lists every planned task" "$out" "TA2 store"
printf 'x = 1\n' > $T/proj/src/auth/m.py; printf 'y = 1\n' > $T/proj/src/auth/s.py
$B submit TA1 --how "x" --result "y" --changed src/auth/m.py,src/auth/s.py --as A1 >/dev/null 2>&1
ok "one review covers the whole module" "$($B test A --as A3 2>&1)" "src/auth/s.py"
$B pass A --close --as A3 >/dev/null 2>&1
ok "the passed module is done" "$(row "SELECT status FROM tasks WHERE id='TA1'")" "^done$"
ok "... and the module that needs it is unlocked (dealt to the free reviewer)" "$(row "SELECT status, owner FROM tasks WHERE id='TB1'")" "^claimed | A3$"
fresh
$B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null; $B setting early_start off --as owner >/dev/null; $B status --as A1 >/dev/null
printf 'project: P\nmodule A: X | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: M\n--TA2: b | files: src/auth/b.py | size: M\nmodule B: Y | folders: src/cart/\n--TB1: c | files: src/cart/c.py | needs: TA1 | size: M\n--TB2: d | files: src/cart/d.py | size: M\n' > $T/proj/chain.txt
out=$($B plan submit chain.txt --as A1)
ok "with 2 agents, a plan whose modules all wait in a line is refused" "$out" "no two modules can be built at the same time"
printf 'project: P\nmodule A: X | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: M\n--TA2: b | files: src/auth/b.py | size: M\n--TA3: c | files: src/auth/c.py | size: M\n--TA4: d | files: src/auth/d.py | size: M\n' > $T/proj/one.txt
ok "... so is one module of many tasks" "$($B plan submit one.txt --as A1)" "no two modules can be built at the same time"
printf 'project: P\nmodule A: X | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: M\n--TA2: b | files: src/auth/b.py | size: M\n' > $T/proj/tiny.txt
ok "a tiny project may stay one module" "$($B plan submit tiny.txt --as A1)" "^PLAN v1 from A1"
printf 'project: P\nmodule A: X | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: M\n--TA2: b | files: src/auth/b.py | needs: TB2 | size: M\nmodule B: Y | folders: src/cart/\n--TB1: c | files: src/cart/c.py | needs: TA1 | size: M\n--TB2: d | files: src/cart/d.py | size: M\nmodule C: Z | folders: src/pay/\n--TC1: e | files: src/pay/e.py | size: M\n' > $T/proj/loop.txt
mkdir -p $T/proj/src/pay
out=$($B plan submit loop.txt --as A1)
ok "two modules that need each other are a loop" "$out" "dependency loop: T[AB]1 -> T[AB]1 -> T[AB]1"
ok "... with the way out" "$out" "a module waits for every module it needs: move the task or merge the modules"
$B setting claim_unit task --as owner >/dev/null
ok "with task claims, one module of many tasks is fine" "$($B plan submit one.txt --as A1)" "^PLAN v[0-9]* from A1"
echo "== lean code rule and whole module briefs (2026-12-18, bench run 10b)"
fresh
ok "the worker prompt asks for the least code" "$($B prompt --as A1)" "least code that fully meets the spec"
ok "... and for no test files of its own" "$($B prompt --as A1)" "Write no test files"
ok "... without cutting what the spec asks to validate" "$($B prompt --as A1)" "never cut validation"
$B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null; $B setting early_start off --as owner >/dev/null; $B status --as A1 >/dev/null
python3 -c "
x = lambda n: (\"Rule %d \" % n) + \"y\" * 2500 + (\" END-A%d\" % n)
a = \"z\" * 280 + \" END-ABOUT\"
print(\"project: P\\nmodule A: X | folders: src/auth/\")
for i in (1, 2, 3):
    print(\"--TA%d: t%d | files: src/auth/f%d.py | size: M | about: %s\" % (i, i, i, a))
    print(\"----spec: \" + x(i))
" > $T/proj/long.txt
$B plan submit long.txt --as A1 >/dev/null; $B plan approve --version $(PV) --as owner >/dev/null
out=$($B claim TA1 --as A2)
ok "a module brief keeps its whole checklist" "$out" "- TA3 t3: z*z END-ABOUT"
ok "... and every spec part of the module" "$out" "END-A3"
no "... nothing is capped" "$out" "brief capped"
echo "== the plan points to the owner's spec sections (2026-12-18, bench run 10c)"
fresh; mkdir -p $T/proj/src/pay
cat > $T/proj/SPEC.md <<'SPEC'
# Shop

Intro text.

## General rules

- Money is never a float.

## 1. `src/auth/a.py`

Login takes an email. EXACT-ONE, with `code`.

```
## not a heading
```
AFTER-FENCE

### 1.1 Lockout

Five failed tries lock it.

## 2. Cart

EXACT-TWO

## 10. Payments

EXACT-TEN
SPEC
$B plan spec --file SPEC.md --as owner >/dev/null
$B status --as A1 >/dev/null
PLANREF() { printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: login | files: src/auth/a.py | size: M | about: Build the login page first, the cart needs its user.\n----spec: #1, #General rules\n--TA2: more | files: src/auth/b.py | needs: TA1 | size: M | about: b\n----spec: #general rules, #1.1\nmodule B: Cart | folders: src/cart/\n--TB1: cart | files: src/cart/c.py | needs: TA1 | size: M | about: c\n----spec: %s\n' "$1" > $T/proj/ref.txt; }
PLANREF '#99'
out=$($B plan submit ref.txt --as A1)
ok "a section the spec does not have is an error, with its line" "$out" "^line 9: the spec has no section #99"
ok "... and lists the sections there are" "$out" "General rules; 1. src/auth/a.py; 1.1 Lockout; 2. Cart; 10. Payments"
no "... a heading inside a code block is not one" "$out" "not a heading"
PLANREF "$(python3 -c "print('the cart must hold things ' * 20)")"
ok "retyping the spec is refused when it has sections" "$($B plan submit ref.txt --as A1)" "^line 9: TB1 retypes the spec (.* characters): name its sections instead, ----spec: #1, #2"
PLANREF '#2'
out=$($B plan submit ref.txt --as A1)
ok "a plan of section names is accepted" "$out" "^PLAN v1 from A1"
ok "the summary names sections no task covers, the intro under the title too" "$out" "NOTE: no task names these spec sections: Shop; 10. Payments$"
$B plan approve --version $(PV) --as owner >/dev/null
out=$($B claim TA1 --as A2)
ok "the brief has the owner's exact words" "$out" 'Login takes an email. EXACT-ONE, with `code`.'
ok "... past a code block" "$out" "AFTER-FENCE"
ok "... with the subsections" "$out" "Five failed tries lock it"
ok "... and the rules for everyone" "$out" "Money is never a float"
ok "... and the planner's short explanation" "$out" "Build the login page first, the cart needs its user"
no "... but no other section (#1 is not #10)" "$out" "EXACT-TEN"
no "... nor the next one" "$out" "EXACT-TWO"
fresh
printf '# S\n\n## 1. One\n\nONE\n\n## Rules\n\nRULE-TEXT\n' > $T/proj/SPEC.md
$B plan spec --file SPEC.md --as owner >/dev/null; $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null; $B status --as A1 >/dev/null
printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: M | about: a\n----spec: #1, #Rules\n--TA2: b | files: src/auth/b.py | size: M | about: b\n----spec: #Rules\n' > $T/proj/mod.txt
$B plan submit mod.txt --as A1 >/dev/null; $B plan approve --version $(PV) --as owner >/dev/null
ok "a module carries a section its tasks share only once" "$($B claim TA1 --as A2 | grep -c RULE-TEXT)" "^1$"
ok "the format explains section names" "$($B plan format --as A1)" "----spec: #3, #General rules"
ok "... and for a plan that never repeats the spec" "$($B plan format --as A1)" "Never explain or repeat the spec"
python3 -c "print('project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S | about: ' + 'w' * 600)" > $P/about.plan
ok "an explanation may be 600 characters" "$(parsef $P/about.plan)" "^OK "
python3 -c "print('project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S | about: ' + 'w' * 601)" > $P/about.plan
ok "... and no more" "$(parsef $P/about.plan)" "^line 3: about longer than 600 characters"
fresh
$B status --as A1 >/dev/null
printf 'project: P\nmodule A: Auth | folders: src/auth/\n--TA1: a | files: src/auth/a.py | size: M | about: a\n----spec: #1\n' > $T/proj/nospec.txt
ok "a section name without an owner's spec is an error" "$($B plan submit nospec.txt --as A1)" "^line 4: #1 names a spec section, but the owner set no spec"
ok "naming only a subsection warns about its parent's own text" "$(PYF 'plan, e = p.parse("project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S\n----spec: #1.1\n"); e += p.fill_spec(plan, "# T\n## 1. One\n\nintro\n\n### 1.1 Sub\n\nx\n\n## 2. Two\n\n### 2.1 Deep\n\ny\n"); print(e, plan["unnamed"])')" "^\[\] \['1. One', '2.1 Deep'\]$"
ok "the title names only the intro, not the whole spec" "$(PYF 'plan, e = p.parse("project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S\n----spec: #T\n"); e += p.fill_spec(plan, "# T\n\nintro\n\n## 1. One\n\nx\n"); print(e, repr(plan["modules"][0]["tasks"][0]["spec"]), plan["unnamed"])')" "^\[\] '# T\\\\n\\\\nintro' \['1. One'\]$"
ok "with several top headings each is a whole section" "$(PYF 'plan, e = p.parse("project: P\nmodule A: X | folders: a/\n--TA1: x | files: a/x | size: S\n----spec: #Part A\n"); e += p.fill_spec(plan, "# Part A\n\n## Sub\n\nx\n\n# Part B\n\ny\n"); print(e, "## Sub" in plan["modules"][0]["tasks"][0]["spec"], plan["unnamed"])')" "^\[\] True \['Part B'\]$"
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
