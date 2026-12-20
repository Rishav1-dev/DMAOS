#!/bin/sh
# Tests for board_again.py: a bug in finished work tags everything built on it REVIEW AGAIN, and after every merge the
# board runs the reviewers' earlier examples again. Throwaway boards under /tmp only.
#   sh tests/test_review_again.sh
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
free() { sql "UPDATE tasks SET status='todo', owner=NULL WHERE status='claimed'" >/dev/null; }  # the board hands work out by itself
do1() {  # do1 TASK EXAMPLE : A1 builds it, A2 passes it
  free
  $B claim $1 --as A1 >/dev/null 2>&1; $B submit $1 --as A1 --result r >/dev/null 2>&1; free; $B test $1 --as A2 >/dev/null 2>&1
  $B pass $1 --close --as A2 --example "$2" 2>&1
}
new() {  # new NAME : A is the base, B uses it, C uses B, D stands alone; A, B, D are finished, C is written and waits for E
  T=/tmp/board-again-tests/$1; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
  $B setting claim_unit module --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
  cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: a.py
--TA1: base | files: a.py | size: M
module B: Pay | folders: b.py
--TB1: pay | files: b.py | needs: TA1 | size: M
module C: End | folders: c.py
--TC1: end | files: c.py | needs: TB1, TE1 | size: M
module D: Web | folders: d.py
--TD1: web | files: d.py | size: M
module E: Extra | folders: e.py
--TE1: extra | files: e.py | size: M
PLAN
  $B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --as owner >/dev/null
  printf 'RATE = 2\n' > $T/proj/a.py; printf 'import a\n\n\ndef pay(x):\n    return x * a.RATE\n' > $T/proj/b.py
  printf 'import b\nEND = b.pay\n' > $T/proj/c.py; echo 'WEB = 1' > $T/proj/d.py; echo 'E = 1' > $T/proj/e.py
  do1 TA1 "import a; print(a.RATE > 0) => True" >/dev/null
  do1 TB1 "import b; print(b.pay(5)) => 10" >/dev/null
  do1 TD1 "import d; print(d.WEB) => 1" >/dev/null
  free; $B claim TE1 --as A2 >/dev/null 2>&1; $B claim TC1 --as A1 >/dev/null 2>&1; $B submit TC1 --as A1 --result r >/dev/null 2>&1
  free
}
fix() {  # fix NEW-CONTENT EXAMPLE : A1 repairs A, A2 passes the fix
  free; $B claim TA2 --as A1 >/dev/null 2>&1; printf '%s\n' "$1" > $T/proj/a.py
  $B submit TA2 --as A1 --result r >/dev/null 2>&1; free; $B test TA2 --as A2 >/dev/null 2>&1; $B pass TA2 --close --as A2 --example "$2" 2>&1
}

echo "== a bug in finished work tags what builds on it"
new one
ok "the board is set up" "$(st TA1; st TB1; st TC1; st TD1)" "^TB1 done A1"
ok "... C is written and waits" "$(st TC1)" "^TC1 written A1"
out=$($B bug TA1 "a.py: RATE is 3 in the spec" --as A2 2>&1)
ok "a fix task is made" "$out" "BUG in TA1: TA2 fixes it"
ok "finished and waiting modules are tagged, also through others" "$out" "REVIEW AGAIN: TB1, TC1 build on TA1. Nothing to do now"
no "one that does not use it is not" "$out" "TD1"
ok "nothing moves before the fix" "$(st TB1; st TC1)" "^TB1 done A1"
out=$($B status --as A2 2>&1)
ok "the status shows the finished one" "$out" "TB1 DONE; REVIEW AGAIN once TA2 passes"
ok "... and the waiting one" "$out" "TC1 WRITTEN, WAITING.*REVIEW AGAIN once TA2 passes"
ok "the dashboard too" "$(cat $T/out/dashboard/data/state.js 2>/dev/null; python3 - <<P
import sqlite3; print(sqlite3.connect('$T/db/b.db').execute("SELECT again FROM tasks WHERE id='TB1'").fetchone()[0])
P
)" "TA2"
out=$(fix "RATE = 3" "import a; print(a.RATE) => 3")
ok "the fix passes: B goes to review again" "$out" "REVIEW AGAIN TB1: TA1, which it builds on, had a bug and has changed"
ok "... with its author kept" "$(st TB1)" "^TB1 \(review\|testing\) A1"
ok "the recheck says which example broke" "$out" "recheck after TA2: 2 of 3 earlier examples still come out right"
ok "D stays finished" "$(st TD1)" "^TD1 done"
ok "C waits for B again" "$(st TC1)" "^TC1 written"
free; out=$($B test TB1 --as A2 2>&1)
ok "the reviewer sees why" "$out" "REVIEW AGAIN TB1: it passed before, and its own code has not changed"
ok "... the bug" "$out" "the bug in TA1: a.py: RATE is 3 in the spec"
ok "... what the fix changed" "$out" "+RATE = 3"
ok "... and the example that differs now" "$out" "print(b.pay(5))"
sql "INSERT INTO examples VALUES('TB1', 'import b; print(b.pay(0))', '0')" >/dev/null
out=$($B pass TB1 --close --as A2 --example "import b; print(b.pay(5)) => 15" 2>&1)
ok "it passes again" "$(st TB1)" "^TB1 done"
free; BOARD_WAIT_SECONDS=1 $B wait --timeout 1 --as A1 >/dev/null 2>&1
no "the tag is gone" "$($B status --as A2 2>&1)" "TB1 DONE"
ok "its new example replaced the one that differed" "$(sql "SELECT want FROM examples WHERE task='TB1'")" "^15$"
no "... which is gone" "$(sql "SELECT want FROM examples WHERE task='TB1'")" "^10$"
ok "... and one that was still right is kept" "$(sql "SELECT want FROM examples WHERE task='TB1'")" "^0$"
do1 TE1 "import e; print(e.E) => 1" >/dev/null
ok "C goes back to its author with what changed" "$(sql "SELECT status || ' ' || COALESCE(fix_by, owner) || ' ' || COALESCE(recheck,'') FROM tasks WHERE id='TC1'")" "CHECK TC1 AGAIN.*TA1"

echo "== a reviewing subagent may report a bug it finds elsewhere"
sql "INSERT INTO events(ts, actor, kind, task, detail) VALUES(strftime('%s','now'), 'board', 'fresh_asked', 'TB1', '{\"label\": \"A2.1\", \"parent\": \"A2\"}')" >/dev/null
sql "UPDATE tasks SET status='testing', reviewer='A2.1', stage_at=strftime('%s','now') WHERE id='TB1'" >/dev/null
$B setting fresh_review on --as owner >/dev/null
ok "board bug works for it" "$($B bug TD1 "d.py: WEB is 2" --as A2.1 2>&1)" "BUG in TD1"

echo "== a fix that changes no code"
new two
$B bug TA1 "a.py: maybe wrong" --as A2 >/dev/null 2>&1
out=$(fix "RATE = 2" "import a; print(a.RATE) => 2")
ok "nothing is reviewed again" "$(st TB1)" "^TB1 done"
no "the tags are gone" "$($B status --as A2 2>&1)" "REVIEW AGAIN"

echo "== a review that runs while the bug is found"
new three
sql "UPDATE tasks SET status='testing', reviewer='A3', stage_at=strftime('%s','now') WHERE id='TB1'" >/dev/null; $B status --as A3 >/dev/null
ok "it is tagged" "$($B bug TA1 "a.py: RATE is 3" --as A2 2>&1)" "REVIEW AGAIN: TB1, TC1"
fix "RATE = 3" "import a; print(a.RATE) => 3" >/dev/null
ok "the running review is left alone" "$(st TB1)" "^TB1 testing"
sql "UPDATE tasks SET status='done' WHERE id='TB1'" >/dev/null; free
BOARD_WAIT_SECONDS=1 $B wait --timeout 1 --as A2 >/dev/null 2>&1
no "afterwards it goes to review once more" "$(st TB1)" "^TB1 done"

echo "== the recheck after a merge, without any bug report"
new four
printf 'import a\na.RATE = 9\nE = 1\n' > $T/proj/e.py
sql "UPDATE examples SET cmd='import e, b; print(b.pay(5))' WHERE task='TB1'" >/dev/null
out=$(do1 TE1 "import e; print(e.E) => 1")
ok "a merge that breaks an earlier example is noticed" "$out" "recheck after TE1: 2 of 3 earlier"
ok "... and its module goes to review again" "$(st TB1)" "^TB1 \(review\|testing\) A1"
new five
out=$(do1 TE1 "import e; print(e.E) => 1")
ok "a merge that breaks nothing" "$out" "recheck after TE1: 3 of 3 earlier"
ok "... sends nothing back" "$(st TB1; st TA1; st TD1)" "^TB1 done"
no "the same merge is not rechecked twice" "$(BOARD_WAIT_SECONDS=1 $B wait --timeout 1 --as A2 2>&1)" "recheck after"

echo "== it ends: a module that keeps breaking goes to the owner"
new six
for i in 1 2 3; do sql "INSERT INTO events(ts, actor, kind, task, detail) VALUES(1, 'board', 'again', 'TB1', '{}')" >/dev/null; done
sql "UPDATE examples SET want='77' WHERE task='TB1'" >/dev/null
do1 TE1 "import e; print(e.E) => 1" >/dev/null
ok "it stays finished" "$(st TB1)" "^TB1 done"
ok "... and the owner is told" "$(sql "SELECT detail FROM events WHERE kind='msg'")" "For the owner: TB1 was reviewed again 3 times"

echo "== the owner's switch"
new seven
$B setting review_again off --as owner >/dev/null
no "off: no tags" "$($B bug TA1 "a.py: RATE is 3" --as A2 2>&1)" "REVIEW AGAIN"
no "... and no recheck" "$(fix "RATE = 3" "import a; print(a.RATE) => 3")" "recheck after"
ok "the setting says so" "$($B setting review_again --as A1)" "review_again = off"

[ $FAILS = 0 ] && echo "ALL PASS" || echo "FAILED CHECKS: $FAILS"
exit $((FAILS > 0))
