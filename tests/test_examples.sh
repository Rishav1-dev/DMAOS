#!/bin/sh
# Tests for checks that run the product and compare what comes out: COMMAND => EXPECTED (2026-12-18).
#   sh tests/test_examples.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-example-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_SECS_PER_UNIT BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print('\n'.join('|'.join(map(str, r)) for r in c.execute(sys.argv[1]))); c.commit()" "$1"; }
new() {  # new MODE : an empty board with two agents here
  T=/tmp/board-example-tests/$1; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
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
chk "python3 -c \"print('one'); print('two')\" => one\\ntwo"
$B setting agents A1,A2 --as owner >/dev/null; mkdir -p $T/proj/shop
ok "the brief shows what is run and what must come out" "$($B claim T1 --as A1; $B brief T1 --as A1)" "total(100, 10))\" => 110"
echo 'def total(net, tax): return net' > $T/proj/shop/money.py
out=$($B submit T1 --result x --as A1 2>&1)
ok "a wrong result is refused" "$out" "checks of T1 failed"
ok "... showing what was expected" "$out" "| expected: 110"
ok "... and what came out" "$out" "| got: 100"
ok "a refusal that does not happen fails too" "$out" "| expected: an error with ValueError"
ok "an arrow inside quotes belongs to the command" "$out" "check 3 PASS"
ok "several lines can be expected" "$out" "check 4 PASS"
printf 'def total(net, tax):\n    if net < 0: raise TypeError("no")\n    return net + tax\n' > $T/proj/shop/money.py
ok "the wrong error is not the expected one" "$($B submit T1 --result x --as A1 2>&1)" "check 2 FAIL"
echo 'def total(net, tax) return' > $T/proj/shop/money.py
ok "a crash is not a result: it never gets to the checks" "$($B submit T1 --result x --as A1 2>&1)" "does not load: SyntaxError"
printf 'def total(net, tax):\n    if net < 0: raise ValueError("no")\n    return net + tax\n' > $T/proj/shop/money.py
ok "right results pass" "$($B submit T1 --result x --as A1 2>&1)" "checks: 4 of 4 passed"

echo "== plans and prompts"
out=$($B plan format --as A1)
ok "the plan format asks for examples" "$out" "=> EXPECTED"
ok "... and for no test files" "$out" "no test files"
ok "the worker prompt too" "$($B prompt --as A1)" "Write no test files"

echo "== a split piece takes its examples along"
new piece
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Wide | folders: wide/
--TA1: assets | files: wide/assets.py | size: L | about: assets
----spec: #1
----check: python3 -c "from wide.assets import A; print(A)" => 1
--TA2: payroll | files: wide/payroll.py | size: L | about: payroll
----spec: #2
----check: python3 -c "from wide.payroll import B; print(B)" => 2
PLAN
$B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --with-checks --as owner >/dev/null; $B claim TA1 --as A1 >/dev/null
$B split TA1 --piece "files=wide/assets.py" --piece "files=wide/payroll.py" --to A2 --as A1 >/dev/null
ok "named by module" "$(sql "select c.cmd from checks c join tasks t on t.id=c.task where t.split_of='TA1'")" "wide.payroll"
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
