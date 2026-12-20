#!/bin/sh
# Tests for rules in other sections, bugs in finished work, shell checks and waiting on a dispute (2026-12-19).
#   sh tests/test_found_bugs.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-bug-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_SECS_PER_UNIT BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print('\n'.join('|'.join(map(str, r)) for r in c.execute(sys.argv[1]))); c.commit()" "$1"; }
new() {  # new MODE : an empty board with two agents
  T=/tmp/board-bug-tests/$1; rm -rf "$T"; mkdir -p "$T/proj/shop" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
}

echo "== a rule about a module that sits in another section"
new xref; $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
cat > $T/proj/SPEC.md <<'SPEC'
# Shop
## 1. `shop/budgets.py`
`class Budgets(books)`:
- `actual(code)`: what was spent.
## 2. `shop/reports.py`
- `income_statement(books)`: income less expenses.
- `total(x)`: adds up.
## 3. `shop/closing.py`
- `close_year(books)`: posts the closing entry.
- Closing entries are left out of `income_statement` and
  `Budgets.actual`. SECOND-LINE
- The entry is dated at the end. UNRELATED
## 4. `shop/cli.py`
- `total [--all]`: a command with the same word.
- Reads its data through `shop/budgets.py`. BY-PATH
SPEC
$B plan spec --file SPEC.md --as owner >/dev/null
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Budgets | folders: shop/budgets.py
--TA1: budgets | files: shop/budgets.py | size: L
----spec: #1
module B: Reports | folders: shop/reports.py
--TB1: reports | files: shop/reports.py | size: L
----spec: #2
module C: Closing | folders: shop/closing.py, shop/cli.py
--TC1: closing | files: shop/closing.py | size: L
----spec: #3
--TC2: cli | files: shop/cli.py | size: L
----spec: #4
PLAN
out=$($B plan submit p.txt --as A1 2>&1); $B plan approve --version 1 --with-checks --as owner >/dev/null
spec() { sql "select spec from tasks where id='$1'"; }
ok "the owner is told which sections reach into other modules" "$out" "rules from other sections added: TA1 (3. shop/closing.py, 4. shop/cli.py), TB1 (3. shop/closing.py)"
ok "a rule naming Class.method reaches that class's task" "$(spec TA1)" "left out of .income_statement. and"
ok "... whole, not just its line" "$(spec TA1)" "SECOND-LINE"
ok "... with where it comes from" "$(spec TA1)" "Also about this part, from section 3. shop/closing.py"
ok "a rule naming the file too" "$(spec TA1)" "BY-PATH"
no "... and nothing else of that section" "$(spec TA1)" "UNRELATED"
ok "a rule naming a function reaches its task" "$(spec TB1)" "SECOND-LINE"
no "the same word in a command is not that function" "$(spec TB1)" "same word"
no "a task that has the section does not get it twice" "$(spec TC1)" "Also about this part, from section 3"
$B claim TA1 --as A1 >/dev/null; echo "x = 1" > $T/proj/shop/budgets.py; $B submit TA1 --result x --as A1 >/dev/null 2>&1
ok "the reviewer judges by it as well" "$($B test TA1 --as A2 2>&1)" "SECOND-LINE"

echo "== a bug in finished work"
new bug; $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
printf '# Shop\n## 1. Base\nBASE-TEXT\n' > $T/proj/SPEC.md; $B plan spec --file SPEC.md --as owner >/dev/null
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: shop/
--TA1: one | files: shop/one.py | size: L
----spec: #1
----check: python3 -c "from shop.one import A; print(A)" => 1
--TA2: two | files: shop/two.py | size: L
----spec: #1
PLAN
$B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --with-checks --as owner >/dev/null
$B claim TA1 --as A1 >/dev/null; echo 'A = 1' > $T/proj/shop/one.py; echo 'B = 1' > $T/proj/shop/two.py
ok "unfinished work is not a bug report" "$($B bug TA1 "x" --as A2 2>&1)" "REFUSED: TA1 is not finished"
$B submit TA1 --result x --as A1 >/dev/null 2>&1; $B test TA1 --as A2 >/dev/null 2>&1; $B pass TA1 --close --as A2 >/dev/null 2>&1
ok "(the module is done)" "$(sql "select status from tasks where id='TA1'")" "done"
out=$($B bug TA1 "shop/two.py: B must be 2 (spec 1)" --as A2 2>&1)
ok "a bug becomes a fix task, past the planned numbers" "$out" "BUG in TA1: TA3 fixes it"
ok "... with the file it names only" "$(sql "select files from tasks where id='TA3'")" '^\["shop/two.py"\]$'
ok "... the finished task's checks, approved" "$(sql "select cmd, approved from checks where task='TA3'")" "print(A)\" => 1|1$"
ok "... its spec part" "$(sql "select spec from tasks where id='TA3'")" "BASE-TEXT"
ok "... and the report in the brief" "$($B claim TA3 --as A1; $B brief TA3 --as A1)" "B must be 2"
ok "one open fix at a time" "$($B bug TA1 "shop/one.py: more" --as A2 2>&1)" "TA3 is already open for TA1"
echo 'B = 2' > $T/proj/shop/two.py
ok "the fix is submitted" "$($B submit TA3 --result x --as A1 2>&1)" "checks: 1 of 1 passed"
$B test TA3 --as A2 >/dev/null 2>&1
ok "... reviewed and closed like any task" "$($B pass TA3 --close --as A2 2>&1)" "TA3"
ok "... to the end" "$(sql "select status from tasks where id='TA3'")" "done"
out=$($B bug TA3 "all of it is wrong" --as A1 2>&1)
ok "no file named: all its files" "$(sql "select files from tasks where id='TA4'")" '^\["shop/two.py"\]$'
sql "update tasks set status='done'" >/dev/null; $B bug TA1 "shop/one.py: a" --as A1 >/dev/null 2>&1; sql "update tasks set status='done'" >/dev/null
$B bug TA1 "shop/one.py: b" --as A1 >/dev/null 2>&1; sql "update tasks set status='done'" >/dev/null
ok "after three fixes the owner decides" "$($B bug TA1 "shop/one.py: c" --as A1 2>&1)" "tell the owner"
ok "an empty report is refused" "$($B bug TA3 " " --as A1 2>&1)" "REFUSED: say what is wrong"
ok "the worker prompt says it" "$($B prompt --as A1)" "board bug TASK"
ok "the help too" "$($B help --agent --as A1)" "board bug TASK"

echo "== checks with shell signs"
new shell; echo 'print("one"); print("two")' > $T/proj/shop/say.py
$B add "Say" --files shop/say.py --as owner >/dev/null
chk() { $B check add T1 "$1" --cmd "$1" --as owner >/dev/null; }
chk 'echo a > out.tmp && cat out.tmp => a'
chk 'python3 shop/say.py | tail -1 => two'
chk 'python3 nothing.py 2>&1 | grep -c Errno; echo end => 1\nend'
chk "python3 -c \"print('a && b | c; d')\" => a && b | c; d"
chk 'python3 -c "import sys; print(sys.argv[1])" $HOME => $HOME'
chk 'false && true => x'
$B claim T1 --as A1 >/dev/null
out=$($B submit T1 --result x --as A1 2>&1)
ok "&& works" "$out" "check 1 PASS"
ok "a pipe works" "$out" "check 2 PASS"
ok "2>&1 and ; work" "$out" "check 3 PASS"
ok "the same signs inside quotes stay text" "$out" "check 4 PASS"
ok "a command without them runs as before, no shell" "$out" "check 5 PASS"
ok "a failing chain fails" "$out" "check 6 FAIL"

echo "== waiting on a dispute"
$B check dispute T1 6 "cannot pass" --as A1 > $T/d.txt
ok "the dispute says how to wait" "$(cat $T/d.txt)" "board wait"
ok "board wait waits while the owner has not decided" "$($B wait --timeout 3 --as A1 2>&1)" "The owner has not decided yet"
( sleep 3; $B check remove T1 6 --as owner >/dev/null ) &
s=$(date +%s); out=$($B wait --timeout 30 --as A1 2>&1); e=$(( $(date +%s) - s )); wait
ok "... and returns when the owner has" "$out" "The owner decided on your dispute"
ok "... soon after" "$([ $e -ge 2 ] && [ $e -le 10 ] && echo soon || echo $e)" "soon"
no "... without the whole brief again" "$out" "^BRIEF"
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
