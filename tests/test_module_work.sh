#!/bin/sh
# Tests for how much work a module holds (bench run 10d): its estimate, plans one module holds up, and split offers
# along the planned tasks. Throwaway boards under /tmp only.
#   sh tests/test_module_work.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-modwork-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_SECS_PER_UNIT BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print('\n'.join('|'.join(map(str, r)) for r in c.execute(sys.argv[1]))); c.commit()" "$1"; }
new() {  # new MODE : an empty board with two agents here
  T=/tmp/board-modwork-tests/$1; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
  printf '# Shop\n## 1. Base\nBASE-TEXT\n## 2. Pay\nPAY-TEXT\n## 3. Stock\nSTOCK-TEXT\n' > "$T/proj/SPEC.md"
  $B plan spec --file SPEC.md --as owner >/dev/null; $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
  $B setting early_start off --as owner >/dev/null
}

echo "== a module everyone waits for"
new lone
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: base/
--TA1: money | files: base/money.py | size: L | about: money
--TA2: journal | files: base/journal.py | needs: TA1 | size: L | about: journal
--TA3: books | files: base/books.py | needs: TA2 | size: M | about: books
module B: Pay | folders: pay/
--TB1: pay | files: pay/pay.py | needs: TA3 | size: L | about: pay
module C: Stock | folders: stock/
--TC1: stock | files: stock/stock.py | needs: TA3 | size: L | about: stock
PLAN
sed -i 's/^\(--T.*\)$/\1\n----spec: #1. Base/' $T/proj/p.txt
out=$($B plan submit p.txt --as A1 2>&1)
ok "a plan whose first module is long and blocks everyone is refused" "$out" "module A .*nothing can be built beside it"
ok "... with its work and its tasks" "$out" "about 257 s: TA1, TA2, TA3"
ok "... and what to do" "$out" "cut it into several modules"
no "... nothing is said about the modules that run side by side" "$out" "module [BC] "
python3 - $T/proj/p.txt <<'PY'
import sys
s = open(sys.argv[1]).read()
s = s.replace("module A: Base | folders: base/", "module A: Money | folders: base/money.py").replace("--TA2: journal", "module B: Journal | folders: base/journal.py, base/books.py\n--TB1: journal").replace("--TA3: books", "--TB2: books").replace("needs: TA2", "needs: TB1").replace("needs: TA3", "needs: TB2").replace("module B: Pay", "module C: Pay").replace("--TB1: pay", "--TC1: pay").replace("module C: Stock", "module D: Stock").replace("--TC1: stock", "--TD1: stock").replace("--TB2: books | files: base/books.py | needs: TB1 | size: M", "--TB2: books | files: base/books.py | needs: TB1 | size: S").replace("files: base/journal.py | needs: TA1 | size: L", "files: base/journal.py | needs: TA1 | size: M")
open(sys.argv[1], "w").write(s)
PY
out=$($B plan submit p.txt --as A1 2>&1)
ok "the same work in shorter modules is accepted, even one after another" "$out" "PLAN v1 from A1.*4 modules"
ok "the owner sees an honest estimate (the longest chain, not 1 min)" "$out" "board's estimate: about [45] min"

new mid
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: base/
--TA1: money | files: base/money.py | size: L | about: money
----spec: #1
--TA2: books | files: base/books.py | needs: TA1 | size: M | about: books
----spec: #1
module B: Pay | folders: pay/
--TB1: pay | files: pay/pay.py | needs: TA2 | size: L | about: pay
----spec: #2
module C: Stock | folders: stock/
--TC1: stock | files: stock/stock.py | needs: TA2 | size: L | about: stock
----spec: #3
PLAN
ok "a shared module of 143 s passes: a new plan would cost more than the wait" "$($B plan submit p.txt --as A1 2>&1)" "PLAN v1 from A1"

echo "== a last module everyone waits for, and small plans"
new last
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Pay | folders: pay/
--TA1: pay | files: pay/pay.py | size: L | about: pay
module B: Stock | folders: stock/
--TB1: stock | files: stock/stock.py | size: L | about: stock
module C: End | folders: end/
--TC1: store | files: end/store.py | needs: TA1, TB1 | size: L | about: store
--TC2: cli | files: end/cli.py | needs: TC1 | size: L | about: cli
PLAN
sed -i 's/^\(--T.*\)$/\1\n----spec: #1. Base/' $T/proj/p.txt
ok "a long last module that waits for all the others is refused too" "$($B plan submit p.txt --as A1 2>&1)" "module C .*nothing can be built beside it"
sed -i 's/size: L/size: S/' $T/proj/p.txt
ok "a small one is fine" "$($B plan submit p.txt --as A1 2>&1)" "PLAN v1 from A1"

echo "== estimates and split offers"
new split
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Wide | folders: wide/, tests/
--TA1: assets | files: wide/assets.py, tests/test_assets.py | size: L | about: build ASSETS
----spec: #1
--TA2: payroll | files: wide/payroll.py, tests/test_payroll.py | size: L | about: build PAYROLL
----spec: #2
--TA3: slips | files: wide/slips.py, tests/test_slips.py | needs: TA2 | size: S | about: build SLIPS
----spec: #3
module B: Other | folders: other/
--TB1: one | files: other/one.py | size: L | about: one
----spec: #1
--TB2: two | files: other/two.py | needs: TB1 | size: L | about: two
----spec: #1
PLAN
$B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --as owner >/dev/null
ok "a module's estimate adds up its planned tasks (L + L + S), not one L" "$($B brief TA1 --as A1)" "effort: about 240 s (hard)"
out=$($B claim TA1 --as A1)
no "no split offer while the other agent has a module to take" "$out" "SPLIT IT?"
$B claim TB1 --as A2 >/dev/null
out=$($B brief TA1 --as A1)
ok "with nothing left for the other agent, a split is offered" "$out" "SPLIT IT? TA1 is hard (about 240 s)"
ok "... along the planned tasks: code stays with its tests, and TA3 with the TA2 it needs" "$out" 'piece "files=wide/payroll.py,tests/test_payroll.py,wide/slips.py,tests/test_slips.py" --piece "files=wide/assets.py,tests/test_assets.py"\|piece "files=wide/assets.py,tests/test_assets.py" --piece "files=wide/payroll.py,tests/test_payroll.py,wide/slips.py,tests/test_slips.py"'
no "a module whose tasks all need each other is not offered a split" "$($B brief TB1 --as A2)" "SPLIT IT?"
cmd=$(printf '%s' "$out" | grep -o 'board split TA1 --piece "[^"]*" --piece "[^"]*"' | head -1 | sed 's/^board //')
ok "the offered command works as printed" "$(eval "$B $cmd --as A1" 2>&1)" "Split TA1"
kid=$(sql "select id from tasks where split_of='TA1'")
out=$($B brief $kid --as A2)
ok "the piece's agent gets its task's text" "$out" "build PAYROLL"
ok "... all of its tasks" "$out" "build SLIPS"
ok "... and the owner's spec for it" "$out" "PAY-TEXT"
no "... not the other part's" "$out" "build ASSETS\|BASE-TEXT"
ok "... with its own estimate" "$out" "effort: about 126 s"
out=$($B brief TA1 --as A1)
ok "the module keeps the rest" "$out" "build ASSETS"
no "... and no longer the piece" "$out" "build PAYROLL\|PAY-TEXT"
ok "... with a smaller estimate" "$out" "effort: about 114 s"

echo "== a split piece brings its own checks (bench run 10e: both agents stood still for 5 minutes)"
new piece
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Wide | folders: wide/, tests/
--TA1: assets | files: wide/assets.py, tests/test_assets.py | size: L | about: build ASSETS
----spec: #1
----check: python3 tests/test_assets.py
--TA2: payroll | files: wide/payroll.py, tests/test_payroll.py | size: L | about: build PAYROLL
----spec: #2
----check: python3 tests/test_payroll.py
----check: python3 -c "open('tests/test_assets.py'); open('tests/test_payroll.py')"
PLAN
$B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --with-checks --as owner >/dev/null
$B claim TA1 --as A1 >/dev/null
$B split TA1 --piece "files=wide/assets.py,tests/test_assets.py" --piece "files=wide/payroll.py,tests/test_payroll.py" --to A2 --as A1 >/dev/null
kid=$(sql "select id from tasks where split_of='TA1'")
ok "a check on the piece's files goes with the piece" "$(sql "select cmd from checks where task='$kid'")" "^python3 tests/test_payroll.py$"
ok "... and the module keeps its own" "$(sql "select cmd from checks where task='TA1'")" "^python3 tests/test_assets.py$"
no "... without the piece's" "$(sql "select cmd from checks where task='TA1'")" "^python3 tests/test_payroll.py$"
ok "... and a check that names files of both" "$(sql "select cmd from checks where task='TA1'")" "test_assets.py.*test_payroll.py"
$B claim $kid --as A2 >/dev/null; mkdir -p $T/proj/wide $T/proj/tests
echo "A = 1" > $T/proj/wide/assets.py; echo "B = 1" > $T/proj/wide/payroll.py; echo "pass" > $T/proj/tests/test_assets.py
echo "raise SystemExit(1)" > $T/proj/tests/test_payroll.py
ok "a piece whose own test fails is refused at its submit" "$($B submit $kid --result p --as A2 2>&1)" "1 of 1 checks of $kid failed"
ok "... so it stays with the agent who can fix it" "$(sql "select status, owner from tasks where id='$kid'")" "claimed|A2"
echo "pass" > $T/proj/tests/test_payroll.py
ok "once it passes it is submitted" "$($B submit $kid --result p --as A2 2>&1)" "checks: 1 of 1 passed"
ok "and the other half can be submitted too" "$($B submit TA1 --result a --as A1 2>&1)" "checks: 2 of 2 passed"

echo "== no more tests than the owner asked for"
new cap; $B setting claim_unit task --as owner >/dev/null
cat > $T/proj/cap.py <<'PY'
import sys
a, b, whole = sys.argv[1:4]
c = """----check: python3 -c "import sys, unittest; sys.exit(unittest.defaultTestLoader.discover('tests', '%s').countTestCases() < %s)"\n"""
s = "project: Shop\nmodule A: Pay | folders: pay/, tests/\n"
s += "--TA1: one | files: pay/a.py, tests/test_a.py | size: M | about: one\n----spec: #1\n" + c % ("test_a.py", a)
s += "--TA2: two | files: pay/b.py, tests/test_b.py | size: M | about: two\n----spec: #1\n" + c % ("test_b.py", b)
if whole != "0": s += (c % ("X", whole)).replace(", 'X'", "")
open("p.txt", "w").write(s)
PY
plan() { (cd $T/proj && python3 cap.py "$@"); $B plan submit p.txt --as A1 2>&1; }
spec() { printf '# Shop\n## 1. Base\nBASE-TEXT. %s\n' "$1" > $T/proj/SPEC.md; $B plan spec --file SPEC.md --as owner >/dev/null; }
spec "The owner expects at least 100 tests in all."
out=$(plan 90 60 0)
ok "minimums adding up to more than the owner's number are refused" "$out" "PLAN NOT ACCEPTED"
ok "... with both numbers" "$out" "minimum test counts add up to 150.*asks for 100"
ok "minimums within it are fine" "$(plan 60 40 0)" "PLAN v1 from A1"
ok "... a little over as well" "$(plan 60 45 0)" "PLAN v2 from A1"
ok "... and one for the whole suite is not added to the files' own" "$(plan 60 40 100)" "PLAN v3 from A1"
no "... but is held to the number too" "$(plan 1 1 300)" "PLAN v4"
spec "Write good tests."
ok "an owner who gave no number: the plan may not invent one" "$(plan 20 20 0)" "minimum test counts add up to 40.*gives no number"
sed -i 's/countTestCases() < 20/countTestCases() for p in [1]); sys.exit(n<20/' $T/proj/p.txt
ok "a minimum over several files counts too" "$($B plan submit p.txt --as A1 2>&1)" "minimum test counts add up to 40"
ok "the format says so" "$($B plan format --as A1)" "No checks and no test files, unless the owner"

echo "== ordinary tasks"
new plain; $B setting claim_unit task --as owner >/dev/null
$B add "big" --files src/a.py,src/b.py,tests/test_a.py,tests/test_b.py --size XL --as owner >/dev/null; $B setting cross_module off --as owner >/dev/null
sql "update settings set value='work' where key='phase'" >/dev/null; BOARD_SPLIT_MIN_SECONDS=60; export BOARD_SPLIT_MIN_SECONDS
out=$($B claim T1 --as A1 2>&1; $B brief T1 --as A1 2>&1)
ok "an offer keeps each file with its test" "$out" 'files=src/a.py,tests/test_a.py;provides=.*files=src/b.py,tests/test_b.py;provides='
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
