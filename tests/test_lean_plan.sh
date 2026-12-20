#!/bin/sh
# Tests for short plans: what is the same for many tasks or checks is written once (2026-12-19).
#   sh tests/test_lean_plan.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-lean-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_SECS_PER_UNIT BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print('\n'.join('|'.join(map(str, r)) for r in c.execute(sys.argv[1]))); c.commit()" "$1"; }
new() {  # new MODE : an empty board with two agents here
  T=/tmp/board-lean-tests/$1; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
  printf '# Shop\n## 1. Base\nBASE-TEXT\n## 2. Pay\nPAY-TEXT\n## 3. Stock\nSTOCK-TEXT\n' > "$T/proj/SPEC.md"
  $B plan spec --file SPEC.md --as owner >/dev/null; $B setting claim_unit module --as owner >/dev/null
}

new run; $B setting claim_unit task --as owner >/dev/null
$B add "Money" --files shop/money.py --as owner >/dev/null
chk() { $B check add T1 "$1" --cmd "$1" --as owner >/dev/null; }
chk "python3 -c \"from shop.money import total; print(total(100, 10))\" => 110"
chk "python3 -c \"from shop.money import total; total(-1, 10)\" => !ValueError"
chk "python3 -c \"f = {'a': 1}; print('x => y')\" => x => y"
try() { $B plan submit "$1" --as A1 2>&1; }

new once
cat > $T/proj/p.md <<'PLAN'
project: Shop
----spec: #1
----spec: every class has to_data()
----run: python3 -c "from shop.money import total; {}"
module A: Money | folders: shop/money.py
--TA1: money | files: shop/money.py | size: L
----spec: #2
----try: print(total(100, 10)) => 110
----try: total(-1, 10) => !ValueError
----check: python3 -c "print({})" => {}
module B: Stock | folders: shop/stock.py
--TB1: stock | files: shop/stock.py | size: L
----spec: #3
----run: python3 -c "from shop.stock import left; {}"
----try: print(left(3)) => 2
PLAN
out=$(try p.md)
ok "a plan with shared lines is accepted, whatever the file is called" "$out" "PLAN v1 from A1"
ok "a try line is put into the run line" "$out" 'python3 -c "from shop.money import total; print(total(100, 10))" => 110$'
ok "... an expected error too" "$out" 'python3 -c "from shop.money import total; total(-1, 10)" => !ValueError$'
ok "a later run line takes over" "$out" 'python3 -c "from shop.stock import left; print(left(3))" => 2$'
ok "a check line is left as it is" "$out" 'python3 -c "print({})" => {}$'
ok "the owner sees what the plan's text is spent on" "$out" "plan text: [0-9]* characters, [0-9]* of them checks"
$B plan approve --version 1 --with-checks --as owner >/dev/null
ok "the board stores the whole command" "$(sql "select cmd from checks where task='TA1' order by n")" '^python3 -c "from shop.money import total; print(total(100, 10))" => 110$'
ok "a spec line above the modules goes to the first module" "$(sql "select spec from tasks where id='TA1'")" "BASE-TEXT"
ok "... and to the last" "$(sql "select spec from tasks where id='TB1'")" "BASE-TEXT"
ok "... typed lines as well" "$(sql "select spec from tasks where id='TB1'")" "every class has to_data"
ok "each task keeps its own part" "$(sql "select spec from tasks where id='TB1'")" "STOCK-TEXT"
no "... and only its own" "$(sql "select spec from tasks where id='TB1'")" "PAY-TEXT"
ok "the shared part comes once" "$(sql "select spec from tasks where id='TB1'" | grep -c BASE-TEXT)" "^1$"
mkdir -p $T/proj/shop
printf 'def total(net, tax):\n    if net < 0: raise ValueError("no")\n    return net + tax\n' > $T/proj/shop/money.py
$B claim TA1 --as A1 >/dev/null
ok "the board runs the filled-in checks" "$($B submit TA1 --result x --as A1 2>&1)" "checks: 3 of 3 passed"

echo "== mistakes"
new bad
printf 'project: Shop\nmodule A: Money | folders: shop/\n--TA1: money | files: shop/money.py | size: L\n----try: print(1) => 1\n' > $T/proj/a.txt
ok "a try line without a run line" "$(try a.txt)" "line 4: a try line needs a ----run: line above it"
printf 'project: Shop\n----run: python3 x.py\nmodule A: Money | folders: shop/\n--TA1: money | files: shop/money.py | size: L\n----check: true\n' > $T/proj/b.txt
ok "a run line without a place" "$(try b.txt)" "line 2: a run line needs {} once"
printf 'project: Shop\n----run: python3 -c "{}"\n----try: print(1) => 1\nmodule A: Money | folders: shop/\n--TA1: money | files: shop/money.py | size: L\n----check: true\n' > $T/proj/c.txt
ok "a try line above the tasks" "$(try c.txt)" "line 3: a check must come after a task line"
printf 'project: Shop\n----spec: #9\nmodule A: Money | folders: shop/\n--TA1: money | files: shop/money.py | size: L\n--TA2: more | files: shop/b.py | size: L\n' > $T/proj/d.txt
ok "a wrong shared section is named" "$(try d.txt)" "line 2: the spec has no section #9"
ok "... once, not for every task" "$(try d.txt | grep -c 'section #9')" "^1$"
printf '```text\nproject: Shop\nmodule A: Money | folders: shop/\n--TA1: money | files: shop/money.py | size: L\n----spec: #1\n```\n' > $T/proj/e.json
ok "marks around the plan do not matter" "$(try e.json)" "PLAN v1 from A1"

echo "== the format asks for short plans"
out=$($B plan format --as A1)
ok "shared spec lines" "$out" "above the first module"
ok "about only for what the spec does not say" "$out" "Only what the spec does not say"
ok "no checks unless the owner asks" "$out" "No checks and no test files, unless the owner"
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
