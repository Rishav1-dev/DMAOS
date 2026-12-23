#!/bin/sh
# Tests for writing early (board_early.py): a module may be written before the ones it needs have passed. It then
# waits, its agent takes other work, and the board checks it once they pass. Throwaway boards under /tmp only.
#   sh tests/test_early_start.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -40; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -40; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_SECS_PER_UNIT BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print('\n'.join('|'.join(map(str, r)) for r in c.execute(sys.argv[1]))); c.commit()" "$1"; }
st() { sql "SELECT id || ' ' || status || ' ' || COALESCE(owner,'-') FROM tasks WHERE id='$1'"; }
new() {  # new NAME [SETTING...] : a planned board, two agents here, TA1 taken by A1
  T=/tmp/board-early-tests/$1; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
  printf '# Shop\n## 1. Base\nBASE-TEXT price(n) gives n times 10\n## 2. Pay\nPAY-TEXT\n## 3. Stock\nSTOCK-TEXT\n## 4. Report\nREPORT-TEXT\n' > "$T/proj/SPEC.md"
  $B plan spec --file SPEC.md --as owner >/dev/null; $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
  [ $# -gt 1 ] && $B setting early_start "$2" --as owner >/dev/null
  cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: base/
--TA1: base | files: base/base.py | size: M
----spec: #1
----check: python3 -c "from base.base import price; print(price(2))" => 20
module B: Pay | folders: pay/
--TB1: pay | files: pay/pay.py | needs: TA1 | size: M
----spec: #2
----check: python3 -c "from pay.pay import due; print(due(2))" => 21
module C: Stock | folders: stock/
--TC1: stock | files: stock/stock.py | needs: TA1 | size: M
----spec: #3
----check: python3 -c "from stock.stock import worth; print(worth(3))" => 30
module D: Report | folders: report/
--TD1: report | files: report/report.py | needs: TC1 | size: M
----spec: #4
----check: python3 -c "from report.report import show; print(show())" => 60
PLAN
  $B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --with-checks --as owner >/dev/null
  mkdir -p $T/proj/base $T/proj/pay $T/proj/stock $T/proj/report
  $B claim TA1 --as A1 >/dev/null
}
base() { printf 'def price(n):\n    return n * %s\n' "$1" > $T/proj/base/base.py; }
pay() { printf 'from base.base import price\n\n\ndef due(n):\n    return price(n) + 1\n' > $T/proj/pay/pay.py; }
stock() { printf 'from base.base import price\n\n\ndef worth(n):\n    return price(n)%s\n' "$1" > $T/proj/stock/stock.py; }

echo "== write early, then wait"
new one
out=$($B claim --as A2)
ok "with nothing else free, an agent starts a module whose need is still being built" "$out" "Claimed TC1"
ok "... the one that others need comes first; the rest is there too" "$($B release TC1 --as A2 >/dev/null; $B claim TB1 --as A2)" "Claimed TB1"
ok "... it hears that TA1 is not finished and what to do" "$out" "TA1.*is being written by A1.*do not wait for it"
ok "... and gets the spec of what it needs, as there is no code yet" "$out" "BASE-TEXT"
pay
out=$($B submit TB1 --as A2 --result "pay done")
ok "the submit does not go to review: the module waits" "$out" "WRITTEN TB1.*waits for TA1"
no "... and no check is run yet" "$out" "check 1 [PF]\|checks of TB1 failed"
ok "... the agent leaves it and gets the next module at once" "$out" "Claimed TC1"
ok "its state" "$(st TB1)" "^TB1 written A2$"
ok "the status shows it as waiting, with its author" "$($B status --as owner)" "TB1 WRITTEN, WAITING (A2 wrote it.*needs TA1"
no "nobody can claim it" "$($B claim TB1 --as A1 2>&1)" "Claimed"
out=$($B claim TD1 --as A1 2>&1)
no "an agent still does one module at a time" "$out" "Claimed"
stock " + 1"
base 10
out=$($B submit TA1 --as A1 --result "base done")
ok "the finished need goes to review as always" "$(st TA1)" "^TA1 review A1$"
ok "its author goes on with a module that needs one still being built" "$out" "Claimed TD1"
out=$($B submit TC1 --as A2 --result "stock done")
ok "reviews come first: the agent gets TA1 to review after its submit" "$out" "TESTING TA1\|REVIEW.*A\b"
ok "TB1 is not checked while TA1 is only in review" "$(st TB1)" "^TB1 written A2$"
out=$($B pass TA1 --close --as A2 2>&1)
ok "TA1 passes: the board checks what waited for it" "$out" "TB1 .*waited for TA1.*1 of 1 checks pass.*review"
ok "... a good one goes to review by itself, for its author" "$(st TB1)" "^TB1 review A2$"
ok "... a bad one goes back to its author" "$out" "TC1 .*waited for TA1.*fail"
ok "... who gets it at once, with the failed check" "$out" "got: 31"
ok "... as its task" "$(st TC1)" "^TC1 claimed A2$"
no "... a fix is not called a failed review" "$out" "it failed its test"
stock ""
out=$($B submit TC1 --as A2 --result "stock fixed")
ok "now the needs are met: the usual submit, with its checks" "$out" "checks: 1 of 1 passed"
ok "... to review" "$(st TC1)" "^TC1 review A2$"
printf 'from stock.stock import worth\n\n\ndef show():\n    return worth(6)\n' > $T/proj/report/report.py
$B submit TD1 --as A1 --result "report done" >/dev/null
ok "a module that needs one in review waits too" "$(st TD1)" "^TD1 written A1$"

echo "== the need fails its review after the module was written"
new two
$B remove TD1 --as owner >/dev/null 2>&1
$B claim TB1 --as A2 >/dev/null; pay; stock ""
$B submit TB1 --as A2 --result "pay" >/dev/null
base 11; sed -i 's/=> 20/=> 22/' $T/proj/p.txt; sql "UPDATE checks SET cmd=replace(cmd,'=> 20','=> 22') WHERE task='TA1'"
$B submit TA1 --as A1 --result "base" >/dev/null
$B submit TC1 --as A2 --result "stock" >/dev/null
out=$($B fail TA1 --tasks TA1 --reason "price must be times 10" --as A2 2>&1)
ok "the fail says at once which waiting modules it touches" "$out" "TB1, TC1 wait for TA1.*Nothing to do now"
ok "... the status flags them" "$($B status --as owner)" "TB1 WRITTEN, WAITING.*TA1 failed its test since"
ok "... but they stay put: nobody spends a turn before TA1 passes" "$(st TB1)" "^TB1 written A2$"
no "... their author is not given them now" "$out" "Claimed T[BC]1"
base 10; sql "UPDATE checks SET cmd=replace(cmd,'=> 22','=> 20') WHERE task='TA1'"
sql "UPDATE tasks SET status='claimed', owner='A1', claimed_at=strftime('%s','now') WHERE id='TA1'"
$B submit TA1 --as A1 --result "base fixed" >/dev/null 2>&1
[ "$(st TA1)" = "TA1 review A1" ] && $B test TA1 --as A2 >/dev/null 2>&1
out=$($B pass TA1 --close --as A2 2>&1)
ok "TA1 passes: the module goes back to its author to be checked again" "$out" "TB1 .*goes back to A2"
ok "... who hears what happened" "$out" "TA1 failed its test after TB1 was written"
ok "... why it failed" "$out" "price must be times 10"
ok "... and what changed in it" "$out" "^ *+ *return n \* 10"
ok "... and that its own checks pass with the new code" "$out" "its checks with the new code: 1 of 1 pass"
ok "... one at a time: the other one waits its turn" "$(st TC1)" "^TC1 todo -$"
out=$($B submit TB1 --as A2 --result "still right" 2>&1)
ok "checked again: it goes to review" "$(st TB1)" "^TB1 review A2$"
ok "... and the next one follows" "$out" "Claimed TC1"

echo "== a need that failed and came back the same"
new three
$B remove TD1 --as owner >/dev/null 2>&1; $B remove TC1 --as owner >/dev/null 2>&1
$B claim TB1 --as A2 >/dev/null; pay; $B submit TB1 --as A2 --result "pay" >/dev/null
base 10; $B submit TA1 --as A1 --result "base" >/dev/null
$B test TA1 --as A2 >/dev/null 2>&1; $B fail TA1 --tasks TA1 --reason "looks odd" --as A2 >/dev/null 2>&1
sql "UPDATE tasks SET status='claimed', owner='A1', claimed_at=strftime('%s','now') WHERE id='TA1'"
$B submit TA1 --as A1 --result "it was right" >/dev/null 2>&1; $B test TA1 --as A2 >/dev/null 2>&1
out=$($B pass TA1 --close --as A2 2>&1)
ok "nothing in it changed, so nobody has to look again" "$(st TB1)" "^TB1 review A2$"

echo "== needs nobody wrote down, bugs, and the wait"
new four
base 10
$B submit TA1 --as A1 --result base >/dev/null 2>&1; $B done TA1 --force --as owner --result ok >/dev/null 2>&1
sql "UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL WHERE status='claimed'"
$B claim TC1 --as A1 >/dev/null; $B claim TB1 --as A2 >/dev/null
printf 'from stock.stock import worth\n\n\ndef due(n):\n    return worth(n) + 1\n' > $T/proj/pay/pay.py
out=$($B submit TB1 --as A2 --result "uses stock" 2>&1)
ok "an import of unfinished work makes it wait, instead of being refused" "$out" "WRITTEN TB1.*waits for TC1"
ok "... and the need is written down" "$(sql "SELECT needs FROM tasks WHERE id='TB1'")" "TC1"
sql "UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL WHERE id='TD1'"
( sleep 2; stock ""; $B done TC1 --force --as owner --result ok >/dev/null 2>&1 ) &
out=$(BOARD_WAIT_SECONDS=25 timeout 30 $B wait --timeout 20 --as A1 2>&1); wait
ok "a need closed by the owner is noticed by whoever waits" "$(st TB1)" "^TB1 \(review\|testing\) A2$"
sql "UPDATE tasks SET status='done' WHERE id='TB1'"; sql "UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL WHERE id='TD1'"
$B claim TD1 --as A2 >/dev/null 2>&1
out=$($B bug TC1 "stock/stock.py: worth ignores an empty shelf" --as A2 2>&1)
ok "a bug found in finished work: the module in hand will wait for the fix" "$out" "TD1 waits for TC2"
printf 'def show():\n    return 60\n' > $T/proj/report/report.py
out=$($B submit TD1 --as A2 --result report 2>&1)
ok "... so it can be handed in now" "$(st TD1)" "^TD1 written A2$"
ok "... and its agent takes the fix" "$out" "Claimed TC2"

echo "== limits"
new off off
out=$($B claim TB1 --as A2 2>&1)
ok "early_start off: a module waits for its needs, as before" "$out" "has to wait: it needs TA1"
new todo
sql "UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL WHERE id='TA1'"
ok "a need nobody has started comes first" "$($B claim TB1 --as A2 2>&1)" "has to wait"
$B setting claim_unit task --as owner >/dev/null
ok "task claims: off unless the owner switches it on" "$($B setting early_start --as owner)" "early_start = off"
$B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
ok "module claims: on unless the owner switches it off" "$($B setting early_start --as owner)" "early_start = on"
new rel
$B claim TB1 --as A2 >/dev/null; pay; $B submit TB1 --as A2 --result pay >/dev/null
no "only its author or the owner may take a waiting module back" "$($B release TB1 --as A1 2>&1)" "RELEASED"
ok "... the author may" "$($B release TC1 --as A2 >/dev/null; $B release TB1 --as A2 2>&1)" "RELEASED TB1"

echo "== whose command ran the checks"
new who
$B status --as A3 >/dev/null; $B claim TB1 --as A2 >/dev/null; pay; $B submit TB1 --as A2 --result pay >/dev/null
base 10; $B submit TA1 --as A1 --result base >/dev/null; $B test TA1 --as A3 >/dev/null 2>&1; $B pass TA1 --close --as A3 >/dev/null 2>&1
ok "a waiting module is checked when its need passes" "$(st TB1)" "^TB1 [rt]e[a-z]* A2$"
ok "... in the name of the agent whose command did it, not of the author, who gave none" "$(sql "SELECT by_agent FROM check_runs WHERE task='TB1' AND n > 0 ORDER BY id LIMIT 1")" "^A3$"

echo "== the plan's shape"
T=/tmp/board-early-tests/shape; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
$B status --as A1 >/dev/null; $B status --as A2 >/dev/null; $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: base/
--TA1: base | files: base/base.py | size: M | about: base
module B: Trade | folders: trade/
--TB1: trade | files: trade/trade.py | needs: TA1 | size: M | about: trade
module C: People | folders: people/
--TC1: payroll | files: people/pay.py | needs: TA1 | size: M | about: payroll
--TC2: budgets | files: people/budget.py | needs: TA1 | size: M | about: budgets
--TC3: projects | files: people/projects.py | needs: TA1, TB1 | size: M | about: projects
PLAN
out=$($B plan submit p.txt --as A1 2>&1; $B plan show --as owner)
ok "the plan says when one task makes a whole module wait" "$out" "module C waits for B only because of TC3"
no "... not for needs most of the module has" "$out" "waits for A only"
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
