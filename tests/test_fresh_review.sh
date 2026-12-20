#!/bin/sh
# Tests for board_fresh.py: nobody reviews work that their own work builds on; a free agent or a subagent does.
# Throwaway boards under /tmp only.
#   sh tests/test_fresh_review.sh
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
new() {  # new NAME : a planned board: B and D need A, C needs nothing
  T=/tmp/board-fresh-tests/$1; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
  $B setting claim_unit module --as owner >/dev/null; $B setting review_example off --as owner >/dev/null
  cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: a/
--TA1: base | files: a/a.txt | size: M
module B: Pay | folders: b/
--TB1: pay | files: b/b.txt | needs: TA1 | size: M
module C: Web | folders: c/
--TC1: web | files: c/c.txt | size: M
module D: End | folders: d/
--TD1: end | files: d/d.txt | needs: TB1 | size: M
PLAN
  $B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --as owner >/dev/null
  mkdir -p $T/proj/a $T/proj/b $T/proj/c $T/proj/d; for x in a b c d; do echo $x > $T/proj/$x/$x.txt; done
  $B claim TA1 --as A1 >/dev/null
}
only() { sql "UPDATE tasks SET status='done', owner='A1' WHERE id='TC1'" >/dev/null; }  # nothing free without a need

echo "== an agent whose own work builds on a module never reviews it"
new one; only
$B claim TB1 --as A2 >/dev/null 2>&1
ok "A2 writes B early" "$($B submit TB1 --as A2 --result r 2>&1; st TB1)" "^TB1 written A2"
$B submit TA1 --as A1 --result r >/dev/null 2>&1
ok "A waits for a review" "$(st TA1)" "^TA1 review A1"
$B release TD1 --as A2 >/dev/null 2>&1
out=$($B test TA1 --as A2 2>&1)
ok "A2 may not take it" "$out" "REFUSED: your own TB1 builds on.*never review it yourself"
out=$($B test A --as A2 2>&1)
ok "... nor by the module's name" "$out" "REFUSED: your own TB1 builds on"
ok "... still waiting" "$(st TA1)" "^TA1 review A1"
out=$(BOARD_WAIT_SECONDS=1 $B wait --timeout 1 --as A2 2>&1)
ok "a waiting agent is told to start a subagent" "$out" "START A REVIEWER: A (by A1) waits for a review"
ok "... and what to do in an app without subagents: one more agent" "$out" "No subagents in your app? Ask your owner to open one more agent"
ok "... with its label" "$out" "You are A2.1, a reviewer"
ok "... which it must give with every call" "$out" "as=\"A2.1\""
ok "... and goes on by itself" "$out" "Do not wait for it"
no "... it is asked once, not at every command" "$($B wait --timeout 1 --as A2 2>&1)" "START A REVIEWER"
ok "another label of its parent may not take it" "$($B test TA1 --as A2.7 2>&1)" "REFUSED: your own .*TB1 builds on"
out=$($B test TA1 --as A2.1 2>&1)
ok "the subagent gets the review" "$out" "REVIEWING module A"
ok "... under its own label" "$(sql "SELECT reviewer FROM tasks WHERE id='TA1'")" "^A2.1$"
ok "... the rules come from the board, not from its parent" "$out" "its opinion does not count"
no "... it sees no other news" "$out" "NEW SINCE\|TOOK"
ok "its label is only for that review: no other task" "$($B show TB1 --as A2.1 2>&1)" "REFUSED: A2.1 is only for the review of A"
ok "... no work" "$($B claim TD1 --as A2.1 2>&1)" "REFUSED: A2.1 is only for the review of A"
ok "... no status, no notes" "$($B status --as A2.1 2>&1; $B post hi --as A2.1 2>&1)" "REFUSED: A2.1 is only"
ok "... its own task it can see" "$($B show TA1 --as A2.1 2>&1)" "a/a.txt"
ok "a label the board did not give out has its parent's stake" "$($B test TA1 --as A2.7 2>&1)" "REFUSED"
$B claim TD1 --as A2 >/dev/null 2>&1
ok "its parent works on meanwhile" "$($B brief TD1 --as A2 2>&1)" "BRIEF TD1"
out=$($B pass TA1 --close --wait --as A2.1 2>&1)
ok "the subagent passes it" "$(st TA1)" "^TA1 done"
ok "... and is told to stop" "$out" "Your review is done. Answer in one line and stop"
no "... with no other work handed to it" "$out" "Claimed\|CONTINUE"
ok "... and its label is spent" "$($B wait --timeout 1 --as A2.1 2>&1)" "REFUSED: A2.1 was only for the review of A, and that is over"
ok "a subagent may not claim work" "$($B claim TD1 --as A2.1 2>&1; $B status --as A2.1 2>&1; sql "SELECT count(*) FROM tasks WHERE owner='A2.1'")" "^0$"
ok "B, written early, goes on to its own review" "$(st TB1)" "^TB1 review A2"

echo "== a subagent that does not come, or stops without a verdict"
new lost; only
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TB1 --as A2 --result r >/dev/null 2>&1; $B release TD1 --as A2 >/dev/null 2>&1
$B submit TA1 --as A1 --result r >/dev/null 2>&1; $B wait --timeout 1 --as A2 >/dev/null 2>&1
sql "UPDATE events SET ts=ts-26 WHERE kind='fresh_asked'" >/dev/null; sql "UPDATE tasks SET stage_at=stage_at-30 WHERE id='TA1'" >/dev/null
out=$($B wait --timeout 1 --as A2 2>&1)
ok "after 25 s it is asked for again" "$out" "asked before: it did not come"
ok "... under the same label" "$out" "You are A2.1, a reviewer"
$B test A --as A2.1 >/dev/null 2>&1
sql "UPDATE agents SET last_seen=last_seen-181 WHERE name='A2.1'" >/dev/null; sql "UPDATE tasks SET stage_at=stage_at-200 WHERE id='TA1'" >/dev/null
out=$($B wait --timeout 1 --as A2 2>&1)
ok "a subagent silent for 3 minutes: the review is open again" "$(st TA1)" "^TA1 review A1"
ok "... for a new one" "$out" "You are A2.2, a reviewer"

echo "== the request is seen at once, also after submit --wait"
new now; only
sql "UPDATE tasks SET status='done' WHERE id='TD1'" >/dev/null
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TA1 --as A1 --result r >/dev/null 2>&1
t0=$(date +%s); out=$(timeout 20 $B submit TB1 --as A2 --result r --wait 2>&1)
ok "submit --wait prints it" "$out" "START A REVIEWER: A"
ok "... and comes back at once instead of waiting on" "$([ $(( $(date +%s) - t0 )) -lt 10 ] && echo fast)" "^fast$"

echo "== through other modules, and after a failed review"
new two; only
sql "UPDATE tasks SET status='claimed', owner='A2' WHERE id='TD1'" >/dev/null; sql "UPDATE tasks SET status='todo', owner=NULL WHERE id='TB1'" >/dev/null
$B submit TA1 --as A1 --result r >/dev/null 2>&1
sql "UPDATE tasks SET status='written' WHERE id='TD1'" >/dev/null
ok "a need of a need counts too" "$($B test TA1 --as A2 2>&1)" "REFUSED: your own TD1 builds on"

echo "== a free agent without a stake goes first: no subagent"
new three; only
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TB1 --as A2 --result r >/dev/null 2>&1; $B release TD1 --as A2 >/dev/null 2>&1
sql "UPDATE tasks SET status='done' WHERE id='TD1'" >/dev/null; BOARD_AUTO_NEXT=0 $B status --as A3 >/dev/null
$B submit TA1 --as A1 --result r >/dev/null 2>&1
no "A2 is not asked for a subagent" "$($B wait --timeout 1 --as A2 2>&1)" "START A REVIEWER"
ok "A3 reviews it itself" "$($B test TA1 --as A3 2>&1)" "REVIEWING module A"

new gone; only
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TB1 --as A2 --result r >/dev/null 2>&1; $B release TD1 --as A2 >/dev/null 2>&1
sql "UPDATE tasks SET status='done' WHERE id='TD1'" >/dev/null; BOARD_AUTO_NEXT=0 $B status --as A3 >/dev/null
$B submit TA1 --as A1 --result r >/dev/null 2>&1
sql "UPDATE agents SET last_seen=last_seen-540 WHERE name='A3'" >/dev/null
ok "an agent seen 9 minutes ago is not here: a subagent is asked for" "$($B wait --timeout 1 --as A2 2>&1)" "START A REVIEWER"
new slow; only
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TB1 --as A2 --result r >/dev/null 2>&1; $B release TD1 --as A2 >/dev/null 2>&1
sql "UPDATE tasks SET status='done' WHERE id='TD1'" >/dev/null; BOARD_AUTO_NEXT=0 $B status --as A3 >/dev/null
$B submit TA1 --as A1 --result r >/dev/null 2>&1; sql "UPDATE tasks SET stage_at=stage_at-61 WHERE id='TA1'" >/dev/null
ok "nor does a review wait long for one that is here but does not take it" "$($B wait --timeout 1 --as A2 2>&1)" "START A REVIEWER"

echo "== no subagent comes at all: the board asks the owner for one more session"
new sess; only
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TB1 --as A2 --result r >/dev/null 2>&1; $B release TD1 --as A2 >/dev/null 2>&1
sql "UPDATE tasks SET status='done' WHERE id='TD1'" >/dev/null
$B submit TA1 --as A1 --result r >/dev/null 2>&1; sql "UPDATE tasks SET stage_at=stage_at-200 WHERE id='TA1'" >/dev/null
later() { sql "UPDATE events SET ts=ts-$1 WHERE kind IN ('fresh_asked','reviewer_wanted')" >/dev/null; }
wanted() { sql "SELECT count(*) FROM events WHERE kind='reviewer_wanted' AND task='TA1'"; }
$B wait --timeout 1 --as A2 >/dev/null 2>&1; later 26; $B wait --timeout 1 --as A2 >/dev/null 2>&1
ok "asked twice: the owner is left alone so far" "$(wanted)" "^0$"
later 26; out=$($B wait --timeout 1 --as A2 2>&1)
ok "nobody came twice: the owner is asked" "$(wanted)" "^1$"
ok "... the agent tells its owner too" "$out" "TELL YOUR OWNER: nobody came to review A.*one more agent window"
no "... and is not asked again itself" "$out" "START A REVIEWER"
later 26; out=$($B wait --timeout 1 --as A2 2>&1)
no "then it is left in peace" "$out" "START A REVIEWER\|TELL YOUR OWNER"
ok "... the owner is asked once" "$(wanted)" "^1$"
ok "board status --owner shows it" "$($B status --as owner 2>&1)" "Review of A waits for a reviewer.*one more agent window"
later 301
ok "after 5 minutes the agent is asked again, in case it can after all" "$($B wait --timeout 1 --as A2 2>&1)" "START A REVIEWER: A"
ok "the new session is handed the review by itself" "$($B wait --timeout 1 --as A3 2>&1)" "REVIEW.*A"
ok "... and may do it" "$($B test TA1 --as A3 2>&1)" "REVIEWING module A\|already"
no "... then the owner's list is clear" "$($B status --as owner 2>&1)" "waits for a reviewer"

echo "== no stake, no subagent; and the owner's switch"
new four
$B claim TC1 --as A2 >/dev/null 2>&1; $B submit TC1 --as A2 --result r >/dev/null 2>&1; $B release TB1 --as A2 >/dev/null 2>&1
$B submit TA1 --as A1 --result r >/dev/null 2>&1
ok "an agent whose work does not need A reviews it itself" "$($B test TA1 --as A2 2>&1)" "REVIEWING module A"
new five; only
OFF=$($B setting fresh_review off --as owner)
$B claim TB1 --as A2 >/dev/null 2>&1; $B submit TB1 --as A2 --result r >/dev/null 2>&1; $B release TD1 --as A2 >/dev/null 2>&1
$B submit TA1 --as A1 --result r >/dev/null 2>&1
ok "off: A2 may review it, as before" "$($B test TA1 --as A2 2>&1)" "REVIEWING module A"
ok "... the setting says so" "$OFF" "fresh_review = off"

[ "$FAILS" = 0 ] && echo "ALL PASSED" || { echo "FAILED CHECKS: $FAILS"; exit 1; }
