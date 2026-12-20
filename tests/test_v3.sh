#!/bin/sh
# CLI tests for board v3 steps 2 to 6 (identity and owner-only flags, briefs, compact output, modules and offers,
# acceptance checks and failure routing). Every section uses a throwaway database and project; nothing real is touched.
#   sh tests/test_v3.sh
set -u
export BOARD_CLAIM_UNIT=task  # this suite tests single tasks; module claims have their own (test_module_work.sh ...)
HERE="$(cd "$(dirname "$0")" && pwd)"
B="python3 $HERE/../board.py"
T=/tmp/board-v3-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT
fresh() {
  rm -rf $T; mkdir -p $T/proj/lib $T/out $T/db
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  printf 'def a():\n    return 1\n' > $T/proj/lib/a.py
  $B setting phase work --as owner >/dev/null  # old suites test the work phase (planning has its own suite)
}
tamper() { python3 -c "
import sys; p = sys.argv[1]; s = open(p).read(); assert 'Module A' in s; open(p, 'w').write(s.replace('Module A', 'Hacked A'))" "$1"; }

echo "== step 2: identity and owner-only flags"
fresh
$B add "Module A" --files lib/a.py --as owner >/dev/null
ok "whoami names the label" "$($B whoami --as a1)" "^A1"
$B claim T1 --as A1 >/dev/null
ok "release --force is owner-only" "$($B release T1 --force --as A2)" "owner-only"
ok "done --force is owner-only" "$($B done T1 --force --as A2)" "owner-only"
$B add "Module B" --files lib/a.py --as owner >/dev/null
ok "claim --ignore-files is owner-only" "$($B claim T2 --ignore-files --as A2)" "owner-only"
no "the owner may use --ignore-files" "$($B claim T2 --ignore-files --as owner)" "owner-only"
no "the owner may use --force" "$($B release T1 --force --as owner)" "owner-only"

echo "== step 2: board admin (enroll, regen, list) with --file"
out=$($B admin enroll A1 --file $T/ids/a1.id)
ok "enroll writes the ID to the file" "$out" "ID written to $T/ids/a1.id"
id1=$(cat $T/ids/a1.id)
no "enroll never prints the ID" "$out" "$id1"
ok "the ID file has mode 600" "$(stat -c %a $T/ids/a1.id)" "^600$"
ok "list shows the identity" "$($B admin list)" "^A1 "
out=$($B admin regen A1 --file $T/ids/a1.id)
ok "regen says the old ID stopped working" "$out" "stopped working"
[ "$id1" != "$(cat $T/ids/a1.id)" ] && r=changed || r=same
ok "regen wrote a new ID" "$r" "changed"
ok "list counts the regeneration" "$($B admin list | grep '^A1 ')" " 1$"

echo "== step 2: signed state backup"
fresh
$B add "Module A" --files lib/a.py --as owner >/dev/null
$B status --as owner >/dev/null
TRUST=$T/db/backup/b.db.state.json
cp $T/out/state.json $T/good-project.json; cp $TRUST $T/good-trusted.json
ok "the project copy is signed" "$(cat $T/out/state.json)" '"sig"'
reset_db() { rm -f $T/db/b.db $T/db/b.db-wal $T/db/b.db-shm; cp $T/good-project.json $T/out/state.json; cp $T/good-trusted.json $TRUST; }

reset_db; tamper $T/out/state.json
out=$($B status 2>&1)
ok "project copy tampered: restored from the trusted copy" "$out" "Module A"
no "project copy tampered: the edit is not restored" "$out" "Hacked"

reset_db; tamper $T/out/state.json; tamper $TRUST
out=$($B status 2>&1)
ok "both tampered: restore refused" "$out" "signature does not match"
ok "both tampered: the board stays empty" "$out" "no tasks yet"

reset_db; rm -f $TRUST
python3 -c "
import json, sys; p = sys.argv[1]; d = json.load(open(p)); d.pop('sig'); json.dump(d, open(p, 'w'))" $T/out/state.json
cp $T/out/state.json $T/unsigned.json
out=$($B status 2>&1)
ok "unsigned file: restore refused" "$out" "not signed"
ok "unsigned file: the board stays empty" "$out" "no tasks yet"
rm -f $T/db/b.db $T/db/b.db-wal $T/db/b.db-shm $TRUST; cp $T/unsigned.json $T/out/state.json
ok "unsigned file accepted once with BOARD_ACCEPT_UNSIGNED=1" "$(BOARD_ACCEPT_UNSIGNED=1 $B status 2>&1)" "Module A"

echo "== step 3: task briefs"
fresh
mkdir -p $T/proj/docs
printf '# First\nfirst-body\n# Second\nsecond-body\n## Second detail\ndetail-body\n# Third\nthird-body\n' > $T/proj/docs/notes.md
printf 'SECRET=1\n' > $T/proj/lib/.env
$B add "Module A" --files lib/a.py --brief "make a() return 2" --ctx "docs/notes.md#Second" --as owner >/dev/null
$B add "Uses A" --files lib/b.py --needs T1 --ctx "lib/.env" --as owner >/dev/null
$B check add T1 "a() returns 2" --as owner >/dev/null
out=$($B brief T1 --as A1)
ok "brief shows the goal" "$out" "goal: make a() return 2"
ok "brief shows the files" "$out" "files: lib/a.py"
ok "brief shows the checks" "$out" "check 1 \[manual\] a() returns 2"
ok "brief shows the named section" "$out" "second-body"
ok "brief keeps the subsections of that section" "$out" "detail-body"
no "brief leaves out the section before" "$out" "first-body"
no "brief leaves out the section after" "$out" "third-body"
out=$($B brief T2 --as A1)
ok "brief shows what the task needs" "$out" "needs T1"
ok "a secret-looking context file is not shown" "$out" "not shown: lib/.env"
no "the secret's content is not printed" "$out" "SECRET"
ok "edit works before a claim" "$($B edit T1 --brief "make a() return 3" --as owner)" "Updated T1"
ok "the edited brief is shown" "$($B brief T1 --as A1)" "return 3"
ok "an agent cannot edit someone else's task" "$($B edit T1 --brief x --as A2)" "only the owner or the task's creator"
$B claim T1 --as A1 >/dev/null
ok "edit is refused after the claim" "$($B edit T1 --brief "x" --as owner)" "can no longer change"

echo "== step 4: compact output"
fresh
for i in 1 2 3 4; do $B add "Module $i with a fairly long title" --files lib/m$i.py --as owner >/dev/null; done
$B claim T1 --as A1 >/dev/null
c=$($B status --as A2 | wc -c); v=$(BOARD_VERBOSE=1 $B status --as A2 | wc -c)
[ "$c" -lt "$v" ] && r="shorter ($c < $v)" || r="not shorter ($c >= $v)"
ok "compact status is shorter than BOARD_VERBOSE=1" "$r" "^shorter"
out=$(BOARD_AGENT=A2 $B prompt)
no "no --as in hints when BOARD_AGENT is set and --as was not typed" "$out" "--as A2"
ok "the hints are still there" "$out" "board wait"
ok "hints keep --as when it was typed" "$(BOARD_AGENT=A2 $B prompt --as A2)" "--as A2"
ok "hints keep --as without BOARD_AGENT" "$($B prompt --as A2)" "--as A2"

echo "== step 5: modules and cross-module offers"
fresh
mkdir -p $T/proj/lib/m1 $T/proj/lib/m2
ok "an agent cannot add a module" "$($B module add M3 --paths lib/m3/ --as A1)" "owner-only"
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B module add M2 --paths lib/m2/ --as owner >/dev/null
$B module assign A1 M1 --as owner >/dev/null
$B module assign A2 M2 --as owner >/dev/null
ok "module list shows paths and agents" "$($B module list)" "M1  paths lib/m1  agents A1"
ok "a task with files outside its module is refused" "$($B add "Bad" --module M1 --files lib/m2/x.py --as owner)" "files outside module M1"
$B add "M2 work" --module M2 --files lib/m2/x.py --as owner >/dev/null
ok "claiming another module's task is refused" "$($B claim T1 --as A1)" "belongs to module M2"
ok "the refusal says cross-module work is off" "$($B claim T1 --as A1)" "cross-module work is off"
ok "own module empty, cross-module off: nothing offered" "$($B status --as A1)" "NOTHING LEFT"
ok "only the owner changes settings" "$($B setting cross_module on --as A1)" "owner-only"
$B setting cross_module on --as owner >/dev/null
out=$($B status --as A1)
ok "cross-module on: the other module's task is offered" "$out" "start T1"
ok "the offer is marked with its module" "$out" "\[module M2\]"
no "a single cross-module offer is never auto-taken" "$out" "CONTINUE"
ok "T1 is still free" "$($B status)" "T1 READY"
ok "an offered cross-module task can be claimed explicitly" "$($B claim T1 --as A1)" "Claimed T1"

echo "== step 5: offer list (cap of 5; never blocked, claimed or proposed)"
fresh
mkdir -p $T/proj/lib/m1
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B module assign A1 M1 --as owner >/dev/null
for i in 1 2 3 4 5 6 7; do $B add "Job $i" --module M1 --files lib/m1/f$i.py --as owner >/dev/null; done
$B add "Blocked job" --module M1 --needs T1 --files lib/m1/g.py --as owner >/dev/null
$B claim T2 --as A3 >/dev/null
$B add "Proposed job" --files lib/m1/p.py --as A1 >/dev/null
ok "an agent's task starts as proposed" "$($B status --full)" "PROPOSED"
out=$($B status --as A1)
ok "several options at a check-in: the agent picks" "$out" "NEXT, pick one"
n=$(printf '%s\n' "$out" | grep -c '^  start T')
ok "at most 5 offers" "$n" "^5$"
ok "the rest is counted" "$out" "+1 more"
no "claimed work is not offered" "$out" "start T2 "
no "blocked work is not offered" "$out" "start T8 "
no "proposed work is not offered" "$out" "start T9 "
$B claim T1 --as A1 >/dev/null
out=$($B submit T1 --how "x" --result "y" --as A1)
ok "after submit the board takes the rest of the module itself" "$out" "CONTINUE: you have T3, T4, T5, T6, T7 of module M1"
no "... but not the task that needs T1 while T1 is only submitted (2026-12-09)" "$out" "T7, T8"

echo "== step 5: one option is auto-taken, tests first, a failed module goes back to its author"
fresh
printf 'def b():\n    return 1\n' > $T/proj/lib/b.py
$B add "Module A" --files lib/a.py --as owner >/dev/null
ok "exactly one option: the board takes it" "$($B status --as A1)" "CONTINUE: you are on T1"
$B add "Module B" --files lib/b.py --as owner >/dev/null
printf 'def a2():\n    return 2\n' >> $T/proj/lib/a.py
BOARD_AUTO_NEXT=0 $B submit T1 --how "run lib/a.py" --result "added a2" --as A1 >/dev/null
ok "tests come before new work" "$($B status --as A2)" "CONTINUE: you are reviewing T1"
out=$($B fail T1 --reason "a2 is wrong" --as A2)
no "the tester is not offered the module it failed" "$out" "on T1"
ok "a third agent cannot claim it while the author is around" "$($B claim T1 --as A3)" "goes back to A1"
out=$($B status --as A1)
ok "the author hears about the failure" "$out" "a2 is wrong"
ok "the author gets the module back" "$out" "on T1"

echo "== step 6: acceptance checks, run by the board at submit and at test; pass and fail"
fresh
printf 'import sys\nraise ValueError("broken here")\n' > $T/proj/lib/bad.py
$B add "Module A" --files lib/a.py --as owner >/dev/null
ok "an agent's check is a draft" "$($B check add T1 "makes a file" --cmd "touch $T/ran" --as A1)" "DRAFT"
ok "only the owner approves a check" "$($B check approve T1 1 --as A1)" "owner-only"
$B check add T1 "bad.py runs" --cmd "python3 lib/bad.py" --as owner >/dev/null
$B check add T1 "the code reads well" --as owner >/dev/null
ok "check list marks drafts, auto and manual" "$($B check list T1)" "1 \[auto\] DRAFT"
out=$($B claim T1 --as A1)
ok "claim prints the brief" "$out" "BRIEF T1"
printf 'def a2():\n    return 2\n' >> $T/proj/lib/a.py
out=$(BOARD_AUTO_NEXT=0 $B submit T1 --how "run lib/a.py" --result "added a2" --as A1)
ok "submit is refused while a check fails" "$out" "1 of 1 checks of T1 failed"
ok "submit shows the failing check and its file:line" "$out" "check 2 FAIL.*at lib/bad.py:2"
[ -e $T/ran ] && r=ran || r=not-run
ok "a draft check never runs" "$r" "not-run"
printf 'print("fine")\n' > $T/proj/lib/bad.py
ok "submit runs the checks first" "$(BOARD_AUTO_NEXT=0 $B submit T1 --how "run lib/a.py" --result "added a2" --as A1)" "checks: 1 of 1 passed"
printf 'import sys\nraise ValueError("broken here")\n' > $T/proj/lib/bad.py
out=$($B test T1 --as A2)
ok "test lists the approved checks" "$out" "2 \[auto\] bad.py runs"
ok "test says drafts are ignored" "$out" "1 draft check not approved"
ok "test runs the checks itself" "$out" "check 2 FAIL"
ok "test finds file:line" "$out" "at lib/bad.py:2"
ok "test shows the stored diff" "$out" "+def a2"
ok "test says how to pass and finish in one step" "$out" "board pass T1 --close --attest 3"
ok "only the tester (or the owner) runs verify" "$($B verify T1 --as A3)" "only the tester"
ok "pass is refused after a failed board run" "$($B pass T1 --attest 3 --as A2)" "have not passed in a board run"
$B fail T1 --as A2 >/dev/null
out=$($B status --as A1)
first=$(printf '%s\n' "$out" | sed -n '/^NEWS:/{n;p;q}')
ok "fail fills in check, file and line by itself" "$first" "check 2 failed at lib/bad.py:2"
ok "fail fills in the excerpt" "$first" "broken here"
ok "the failure is first in the author's ping" "$first" "T1"
ok "the brief shows the last failure" "$($B brief T1 --as A1)" "last failure: check 2 at lib/bad.py:2"
printf 'print("fine")\n' > $T/proj/lib/bad.py
$B claim T1 --as A1 >/dev/null 2>&1
printf '# fixed\n' >> $T/proj/lib/a.py
BOARD_AUTO_NEXT=0 $B submit T1 --how "run lib/a.py" --result "fixed" --as A1 >/dev/null
out=$($B test T1 --as A2)
ok "a clean board run passes" "$out" "check 2 PASS"
ok "pass needs the manual check attested" "$($B pass T1 --close --as A2)" "manual checks 3 need your attestation"
out=$($B pass T1 --attest 3 --close --as A2)
ok "pass --close passes and finishes in one step" "$out" "DONE T1"
ok "the task is done" "$($B status)" "all done"

echo "== cheaper flow: one review per module, board wait"
fresh
mkdir -p $T/proj/lib/m1 $T/proj/lib/m2
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B module add M2 --paths lib/m2/ --as owner >/dev/null
$B module assign A1 M1 --as owner >/dev/null
$B module assign A2 M2 --as owner >/dev/null
$B add "M1 part one" --module M1 --files lib/m1/f1.py --as owner >/dev/null
$B add "M1 part two" --module M1 --files lib/m1/f2.py --as owner >/dev/null
$B add "M2 only part" --module M2 --files lib/m2/g1.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null; printf 'x = 1\n' > $T/proj/lib/m1/f1.py
out=$($B submit T1 --how "python3 lib/m1/f1.py" --result "f1" --as A1)
ok "the author goes on to the next task of its module" "$out" "CONTINUE: you are on T2"
ok "the other agent takes its own module's work" "$($B status --as A2)" "CONTINUE: you are on T3"
ok "a module is not reviewed while one of its tasks is open" "$($B test M1 --as A3)" "not ready for review yet: still open T2"
printf 'y = 2\n' > $T/proj/lib/m1/f2.py
out=$($B submit T2 --how "python3 lib/m1/f2.py" --result "f2" --as A1)
ok "nothing for the author yet: it is told to wait, not to poll" "$out" "board wait"
printf 'z = 3\n' > $T/proj/lib/m2/g1.py
out=$($B submit T3 --how "python3 lib/m2/g1.py" --result "g1" --as A2)
ok "the complete module goes to review in one piece" "$out" "REVIEWING module M1: T1, T2"
ok "the review shows every task's diff" "$out" "+y = 2"
ok "with git off the reviewer is told the merge test did not run" "$out" "^  No merge test: git is not set up"
ok "the reviewer is told how to finish" "$out" "CONTINUE: you are reviewing M1"
out=$($B wait --timeout 5 --as A1)
ok "board wait hands over the review that became ready" "$out" "REVIEWING module M2: T3"
ok "only the reviewer passes a module" "$($B pass M1 --as A3)" "nothing of module M1 is under your review"
ok "a module fail must name its tasks" "$($B fail M1 --reason "x" --as A2)" "name the failing tasks"
out=$($B fail M1 --tasks T2 --reason "f2 is wrong" --close --as A2)
ok "only the named task fails" "$out" "FAILED T2"
ok "the rest of the module passes and is finished" "$out" "DONE T1"
st=$($B status --full)
ok "T1 is done" "$st" "T1.*DONE"
ok "the failed task waits for its author" "$($B claim T2 --as A3)" "goes back to A1"
ok "an agent with nothing to do waits, then says so" "$($B wait --timeout 2 --as A3)" "Still nothing for you after 2 s"
out=$($B pass M2 --close --as A1)
ok "a reviewed module passes and finishes in one command" "$out" "PASSED module M2: T3"
ok "the author gets its failed task back" "$out" "CONTINUE: you are on T2"
printf 'y = 3\n' > $T/proj/lib/m1/f2.py
$B submit T2 --how "python3 lib/m1/f2.py" --result "fixed" --as A1 >/dev/null
out=$($B wait --timeout 5 --as A2)
ok "only the resubmitted task is reviewed again" "$out" "REVIEWING module M1: T2,"
no "the passed task is not reviewed again" "$out" "T1, T2"
$B pass M1 --close --as A2 >/dev/null
ok "everything done: board wait ends at once" "$($B wait --timeout 30 --as A1)" "NOTHING LEFT FOR YOU. Tell the owner"

echo "== batch work per module: claim and submit a whole module at once"
fresh
mkdir -p $T/proj/lib/m1 $T/proj/lib/m2
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B module add M2 --paths lib/m2/ --as owner >/dev/null
$B module assign A1 M1 --as owner >/dev/null
$B module assign A2 M2 --as owner >/dev/null
for i in 1 2 3; do $B add "M1 job $i" --module M1 --files lib/m1/f$i.py --brief "write f$i" --as owner >/dev/null; done
$B add "M2 job" --module M2 --files lib/m2/g.py --as owner >/dev/null
$B check add T2 "f2 exists" --cmd "test -f lib/m1/f2.py" --as owner >/dev/null
ok "an agent cannot claim another agent's module" "$($B claim M1 --as A2)" "module M1 is not yours"
out=$($B claim M1 --as A1)
ok "claim M1 takes every ready task of the module" "$out" "Claimed T1, T2, T3 of module M1"
ok "and prints every brief" "$out" "BRIEF T3"
ok "a second batch claim is refused while the first is open" "$($B claim M1 --as A1)" "already on T1"
printf 'a = 1\n' > $T/proj/lib/m1/f1.py; printf 'c = 3\n' > $T/proj/lib/m1/f3.py
out=$($B submit M1 --result "all three" --as A1)
ok "one failing check stops the whole batch" "$out" "checks of T2 failed, so nothing was submitted"
ok "nothing was submitted" "$($B status --full)" "T1.*IN PROGRESS"
printf 'b = 2\n' > $T/proj/lib/m1/f2.py
out=$($B submit M1 --result "all three" --as A1)
ok "the batch is submitted once every check passes" "$out" "Submitted T1, T2, T3 (module M1)"
ok "each task keeps its own diff" "$($B diff T3)" "added.*lib/m1/f3.py"
out=$($B status --as A2)
ok "the module still gets one review by another agent" "$out" "REVIEWING module M1: T1, T2, T3"
ok "the review reruns the task's checks" "$out" "check 1 PASS"
ok "and shows every task's diff" "$out" "+b = 2"
ok "the module passes and closes in one command" "$($B pass M1 --close --as A2)" "DONE T1, T2, T3"

echo "== batch work and inactivity: one live agent keeps all its tasks, a silent one loses all"
fresh
mkdir -p $T/proj/lib/m1
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B module assign A1 M1 --as owner >/dev/null
$B add "J1" --module M1 --files lib/m1/j1.py --as owner >/dev/null
$B add "J2" --module M1 --files lib/m1/j2.py --as owner >/dev/null
$B claim M1 --as A1 >/dev/null
for i in 1 2 3 4; do printf 'x = %s\n' $i > $T/proj/lib/m1/j1.py; sleep 1; done
out=$(BOARD_INACTIVE_MINUTES=0.05 $B status --full --as A2)
ok "writing one task's files keeps the agent's other task" "$out" "T2.*IN PROGRESS"
sleep 4
out=$(BOARD_INACTIVE_MINUTES=0.05 $B status --full --as A2)
ok "a silent agent loses every task it held" "$out" "T1.*INCOMPLETE"
ok "including the untouched one" "$out" "T2.*INCOMPLETE"

echo "== board try, effort estimates, split suggestions and independent splits"
fresh
mkdir -p $T/proj/lib/m1
printf 'import sys\nsys.path.insert(0, "lib/m1")\nimport a, b\nassert a.f() + b.g() == 3\n' > $T/proj/lib/m1/check.py
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B module assign A1 M1 --as owner >/dev/null
$B add "Two parts" --module M1 --files lib/m1/a.py,lib/m1/b.py --brief "a.f() returns 1 and b.g() returns 2" --as owner >/dev/null
$B check add T1 "both parts work together" --cmd "python3 lib/m1/check.py" --as owner >/dev/null
ok "try needs a task you hold" "$($B try --as A1)" "you hold no such task"
$B claim T1 --as A1 >/dev/null
out=$($B try --as A1)
ok "try runs your own task's approved checks" "$out" "T1 check 1 FAIL"
ok "try sums up" "$out" "1 of 1 checks failed"
out=$($B estimate T1)
ok "estimate shows the task's effort" "$out" "T1   M1"
ok "estimate counts the checks" "$out" "checks [0-9]* asserts"
$B status --as A2 >/dev/null
export BOARD_SPLIT_MIN_SECONDS=0 BOARD_SPLIT_FACTOR=0
ok "a long-running task with a free agent gets a split suggestion" "$($B try --as A1)" "SPLIT? T1 has run"
no "only one suggestion per task" "$($B try --as A1)" "SPLIT?"
unset BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
ok "pieces may not share a file" "$($B split T1 --piece 'files=lib/m1/a.py' --piece 'files=lib/m1/a.py' --to A2 --as A1)" "share a file"
ok "pieces must cover the task's files" "$($B split T1 --piece 'files=lib/m1/a.py' --piece 'files=lib/m1/x.py' --to A2 --as A1)" "must cover exactly"
ok "pieces must be independent" "$($B split T1 --piece 'files=lib/m1/a.py;provides=f;uses=g' --piece 'files=lib/m1/b.py;provides=g' --to A2 --as A1)" "not independent"
sleep 1; printf '# started\n' > $T/proj/lib/m1/b.py
ok "a started part cannot go to another agent" "$($B split T1 --piece 'files=lib/m1/a.py;provides=f' --piece 'files=lib/m1/b.py;provides=g' --to A2 --as A1)" "already changed since the claim"
rm -f $T/proj/lib/m1/b.py
ok "only the task's agent splits it" "$($B split T1 --piece 'files=lib/m1/a.py' --piece 'files=lib/m1/b.py' --to A2 --as A3)" "only the agent working on T1"
out=$($B split T1 --piece 'files=lib/m1/a.py;provides=f' --piece 'files=lib/m1/b.py;provides=g' --to A2 --as A1)
ok "an independent split is accepted" "$out" "Split T1: you keep lib/m1/a.py; T2 (lib/m1/b.py) goes to A2"
ok "the split-off part is reserved" "$($B claim T2 --as A3)" "reserved for A2"
ok "its agent gets it even outside its own module" "$($B status --as A2)" "CONTINUE: you are on T2"
printf 'def f():\n    return 1\n' > $T/proj/lib/m1/a.py
out=$($B submit T1 --result "a" --as A1)
ok "the parent's checks wait for its parts" "$out" "checks of T1 run once every split part is submitted"
printf 'import a\ndef g():\n    return 2\n' > $T/proj/lib/m1/b.py
ok "a part that imports its sibling is refused at submit" "$($B submit T2 --result "b" --as A2)" "imports a, which belongs to T1"
printf 'def g():\n    return 2\n' > $T/proj/lib/m1/b.py
out=$(BOARD_REVIEW_GRACE_SECONDS=0 $B submit T2 --result "b" --wait --as A2)  # A3 was seen but never takes it
ok "submit --wait goes straight on to the next work: one review of both parts" "$out" "REVIEWING module M1: T1, T2"
ok "the parent's checks run on the combined result" "$out" "check 1 PASS"
ok "an author reviewing split work is warned" "$out" "WARNING: A2 reviews module M1 including its own work (T2)"
ok "... and the news says so in words" "$($B status --as A1)" "A2 reviews module M1 including its own work (T2), because"
out=$(BOARD_WAIT_SECONDS=3 $B pass M1 --close --wait --as A2)
ok "pass --close --wait finishes both parts" "$out" "DONE T1, T2"
ok "... and nothing is left" "$out" "NOTHING LEFT FOR YOU"
no "no second review of the split-off part" "$($B test M1 --as A1 2>&1)" "REVIEWING"

echo "== board balance: about the same effort for every agent"
fresh
for i in 1 2 3 4; do $B add "Job $i" --files lib/j$i.py --brief "$(printf 'x%.0s' $(seq 1 $((i * 300))))" --as owner >/dev/null; done
$B add "Job 5" --files lib/j1.py --as owner >/dev/null
out=$($B balance --agents A1,A2)
ok "balance shows a plan per agent" "$out" "^A1 .*units"
ok "tasks that share a file stay together" "$out" "T1+T5\|T5+T1"
ok "applying the plan is owner-only" "$($B balance --agents A1,A2 --apply --as A1)" "owner-only"
ok "the owner applies it" "$($B balance --agents A1,A2 --apply --as owner)" "Applied"
ok "each agent now has its own module" "$($B module list)" "W-A2 .*agents A2"

echo "== automatic balancing (on by default; acts once the owner names the team)"
fresh
for i in 1 2 3 4; do $B add "Job $i" --files lib/j$i.py --brief "$(printf 'x%.0s' $(seq 1 $((i * 400))))" --as owner >/dev/null; done
ok "without a named team nothing is split" "$($B module list)" "No modules yet"
ok "only the owner names the team" "$($B setting agents A1,A2 --as A1)" "owner-only"
$B setting agents A1,A2 --as owner >/dev/null
ml=$($B module list)
ok "naming the team splits the work into one module per agent" "$ml" "W-A1 .*agents A1"
ok "the second agent gets its own module" "$ml" "W-A2 .*agents A2"
load=$($B estimate | grep '^LOAD')
ok "the loads are close" "$load" "A1 .*A2"
$B add "Job 5" --files lib/j5.py --as owner >/dev/null
ok "a task added later waits in the pool" "$($B estimate T5)" "T5   POOL"
out=$($B wait --timeout 3 --as A1)
ok "an agent takes its round at once" "$out" "CONTINUE: you are on T4"
$B setting auto_balance off --as owner >/dev/null
$B add "Job 6" --files lib/j6.py --as owner >/dev/null
no "auto_balance off leaves new tasks unassigned" "$($B estimate T6)" "T6   W-A"
no "auto_balance off releases the pool" "$($B estimate T5)" "POOL"

echo "== dealing in rounds: part of the work up front, the rest to whoever finishes first"
fresh
for i in 1 2 3 4 5 6; do $B add "Job $i" --files lib/r$i.py --brief "$(printf 'x%.0s' $(seq 1 400))" --as owner >/dev/null; done
$B setting agents A1,A2 --as owner >/dev/null
est=$($B estimate)
ok "the first round gives A1 part of the work" "$(printf '%s\n' "$est" | grep -c ' W-A1 ')" "^2$"
ok "and A2 the same" "$(printf '%s\n' "$est" | grep -c ' W-A2 ')" "^2$"
ok "the rest waits in the pool" "$(printf '%s\n' "$est" | grep -c ' POOL ')" "^2$"
ok "nobody claims a pool task directly" "$($B claim T5 --as A1)" "waits in the pool"
ok "A1 takes its round" "$($B wait --timeout 3 --as A1)" "CONTINUE: you have T1, T2"
ok "A2 takes its round" "$($B wait --timeout 3 --as A2)" "CONTINUE: you have T3, T4"
out=$($B submit W-A1 --how "x" --result "y" --as A1)
ok "whoever finishes first gets the next round in the same command" "$out" "Claimed T5 of module W-A1"
out=$($B submit W-A2 --how "x" --result "y" --as A2)
ok "the next free agent gets what is left" "$out" "Claimed T6 of module W-A2"
no "no review while its author still has a round" "$out" "REVIEWING"
out=$($B submit W-A1 --how "x" --result "y" --as A1)
no "nothing to review until the other module is finished" "$out" "REVIEWING"
out=$($B submit W-A2 --how "x" --result "y" --as A2)
ok "one review covers every round of a module" "$out" "REVIEWING module W-A1: T1, T2, T5"

echo "== a team named before the tasks are added still gets full first rounds"
fresh
$B setting agents A1,A2 --as owner >/dev/null
for i in 1 2 3 4 5 6; do $B add "Job $i" --files lib/r$i.py --brief "$(printf 'x%.0s' $(seq 1 400))" --as owner >/dev/null; done
est=$($B estimate)
ok "A1's round grows with the work added" "$(printf '%s\n' "$est" | grep -c ' W-A1 ')" "^2$"
ok "and A2's too" "$(printf '%s\n' "$est" | grep -c ' W-A2 ')" "^2$"
ok "the rest still waits in the pool" "$(printf '%s\n' "$est" | grep -c ' POOL ')" "^2$"
$B wait --timeout 3 --as A1 >/dev/null
$B add "Job 7" --files lib/r7.py --brief "$(printf 'x%.0s' $(seq 1 4000))" --as owner >/dev/null
no "a round already started is not topped up" "$($B estimate T7)" "W-A1"

echo "== rounds keep dependencies together"
fresh
for i in 1 2 3 4; do $B add "Job $i" --files lib/r$i.py --brief "$(printf 'x%.0s' $(seq 1 400))" --as owner >/dev/null; done
$B add "Job 5" --files lib/r5.py --needs T1 --brief "$(printf 'x%.0s' $(seq 1 400))" --as owner >/dev/null
$B setting agents A1,A2 --as owner >/dev/null
ok "a pool task goes with the task it needs" "$($B estimate T5)" "T5   W-A1"
$B wait --timeout 3 --as A1 >/dev/null
$B wait --timeout 3 --as A2 >/dev/null
$B add "Job 6" --files lib/r6.py --needs T2 --brief "$(printf 'x%.0s' $(seq 1 4000))" --as owner >/dev/null
out=$($B submit W-A1 --how "x" --result "y" --as A1)
no "the task that needs it waits until it is merged, not just submitted (2026-12-09)" "$out" "Claimed .*T5"
ok "... it waits" "$($B status --full --as owner)" "T5.*WAITING"
no "work that needs another agent's task is not dealt to someone else" "$($B estimate T6)" "W-A1"
out=$($B submit W-A2 --how "x" --result "y" --as A2)
ok "it goes to the agent whose task it needs" "$($B estimate T6)" "T6   W-A2"

echo "== adaptive team: a second agent joins only when the work repays it; rounds have a minimum size"
fresh
for i in 1 2 3 4; do $B add "Tiny $i" --files lib/t$i.py --as owner >/dev/null; done  # 4 x 1 unit: about 48 s in all
$B setting agents A1,A2 --as owner >/dev/null
est=$($B estimate)
ok "a small job goes to one agent, whole" "$(printf '%s\n' "$est" | grep -c ' W-A1 ')" "^4$"
ok "... the second agent gets none of it" "$(printf '%s\n' "$est" | grep -c ' W-A2 ')" "^0$"
ok "... and nothing waits in the pool" "$(printf '%s\n' "$est" | grep -c ' POOL ')" "^0$"
ok "the one agent takes it in one round" "$($B wait --timeout 3 --as A1)" "CONTINUE: you have T1, T2, T3, T4"
$B submit W-A1 --how "x" --result "y" --as A1 >/dev/null 2>&1
ok "the other agent still reviews it" "$($B wait --timeout 3 --as A2)" "REVIEWING module W-A1"
fresh
for i in 1 2 3 4; do $B add "Job $i" --files lib/j$i.py --brief "$(printf 'x%.0s' $(seq 1 400))" --as owner >/dev/null; done
$B setting agents A1,A2 --as owner >/dev/null
ok "a job big enough brings in the second agent" "$($B estimate | grep -c ' W-A2 ')" "^1$"
fresh
for i in $(seq 1 12); do $B add "Small $i" --files lib/s$i.py --as owner >/dev/null; done  # 12 x 1 unit
$B setting agents A1,A2,A3 --as owner >/dev/null  # a share would be 12/6 = 2 units; the minimum is 30 s = 2.5 units
ok "a round is never smaller than the minimum (about 30 s of work)" "$($B estimate | grep -c ' W-A1 ')" "^3$"
ok "... for every agent dealt" "$($B estimate | grep -c ' W-A2 ')" "^3$"
# (after 3 finished tasks the board uses its own measured seconds per unit instead of the 12 s default)

echo "== finish-time team: another agent joins when it would finish the work sooner, start-up included"
br() { printf 'x%.0s' $(seq 1 $1); }  # a brief of N characters: 400 = 1 unit = 12 s
five() {  # T1, a 5-minute task: 1 unit + 8 heavy check loops x 3 units = 25 units = 300 s (briefs stop at 2000 characters)
  $B add "Five minutes" --files lib/f.py --as owner >/dev/null
  for i in 1 2 3 4 5 6 7 8; do echo "for _ in range(1000): pass"; done > $T/proj/lib/chk_f.py
  $B check add T1 "it runs" --cmd "python3 lib/chk_f.py" --as owner >/dev/null
}
fresh
$B add "One minute" --files lib/m.py --brief "$(br 1600)" --as owner >/dev/null
$B add "Quick a" --files lib/qa.py --brief "$(br 100)" --as owner >/dev/null
$B add "Quick b" --files lib/qb.py --brief "$(br 100)" --as owner >/dev/null
$B setting agents A1,A2 --as owner >/dev/null
est=$($B estimate)
ok "a 1-minute task does not take the quick ones with it" "$(printf '%s\n' "$est" | grep -c ' W-A2 ')" "^2$"
ok "... it is a round of its own" "$(printf '%s\n' "$est" | grep -c ' W-A1 ')" "^1$"
fresh
five
$B add "Half minute" --files lib/h.py --brief "$(br 600)" --as owner >/dev/null
$B setting agents A1,A2 --as owner >/dev/null
ok "next to a 5-minute task, a 30 s task goes to the second agent" "$($B estimate T2)" "T2   W-A2"
fresh
five
$B setting agents A1,A2 --as owner >/dev/null
$B wait --timeout 3 --as A1 >/dev/null
$B add "Half minute" --files lib/h.py --brief "$(br 600)" --as owner >/dev/null
$B wait --timeout 3 --as A2 >/dev/null
ok "an agent busy for 5 more minutes does not hold back new work" "$($B estimate T2)" "T2   W-A2"
fresh
five
$B setting agents A1,A2 --as owner >/dev/null
$B wait --timeout 3 --as A1 >/dev/null
python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update tasks set claimed_at=? where id='T1'\", (time.time()-290,)); c.commit()"
$B add "Half minute" --files lib/h.py --brief "$(br 600)" --as owner >/dev/null
$B wait --timeout 3 --as A2 >/dev/null
ok "... but work waits for an agent about to finish, when that is sooner" "$($B estimate T2)" "T2   POOL"

echo "== estimates learn from history: a prior, a floor and a spread"
hist() {  # finished tasks that took the given seconds each (1 unit apiece), before any team is named
  i=0; for s in "$@"; do i=$((i+1)); $B add "Hist $i" --files lib/h$i.py --as owner >/dev/null; done
  python3 - "$T/db/b.db" "$@" <<'PY'
import sqlite3, sys, time
con = sqlite3.connect(sys.argv[1]); t0 = time.time() - 100000
ids = [r[0] for r in con.execute("select id from tasks where title like 'Hist %' order by rowid")]
for k, (tid, s) in enumerate(zip(ids, sys.argv[2:])):
    con.execute("insert into events(ts,actor,kind,task,detail) values(?,?,?,?,?)", (t0 + k * 1000, "H", "claim", tid, "{}"))
    con.execute("insert into events(ts,actor,kind,task,detail) values(?,?,?,?,?)", (t0 + k * 1000 + float(s), "H", "submit", tid, "{}"))
    con.execute("update tasks set status='done' where id=?", (tid,))
con.commit()
PY
}
fresh
hist 0.5 0.5 0.5
ok "tasks submitted within a second of their claim say nothing about time" "$($B estimate | head -1)" "1 unit = 12 s, default"
fresh
hist 3 3 3
ok "a task done in a few seconds is real work and counts (fast agents finish small tasks in 2-5 s)" "$($B estimate | head -1)" "from 3 finished tasks"
fresh
hist 6 6 6
out=$($B estimate | head -1)
ok "a short history is blended with the default, not trusted alone" "$out" "1 unit = 9 s"
ok "... the header says what the unit is built from" "$out" "from 3 finished tasks and the 12 s default"
fresh
hist $(for i in $(seq 1 30); do echo 20; done)
ok "a long history outweighs the default" "$($B estimate | head -1)" "1 unit = 1[89] s"
fresh
hist 10 10 10 10 10 10 10 10 25 30
ok "estimate shows how far tasks run over their estimate" "$($B estimate | head -1)" "9 in 10 took at most 2.5x"
$B add "Big" --files lib/big.py --brief "$(br 8000)" --as owner >/dev/null
$B claim T11 --as A1 >/dev/null
e=$($B estimate T11 | sed -n 's/.*9 in 10 within *\([0-9]*\) s.*/\1/p')  # the hint fires past it
back() { python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update tasks set claimed_at=? where id='T11'\", (time.time()-$1*$e,)); c.commit()"; }
$B status --as A2 >/dev/null
back 0.9
no "no split suggestion while a task is within its 9-in-10 time" "$($B heartbeat --as A1 2>&1)" "SPLIT?"
$B status --as A2 >/dev/null
back 1.1
ok "a split suggestion once it runs past its 9-in-10 time" "$($B heartbeat --as A1 2>&1)" "SPLIT? T11 has run"

echo "== better estimates: a size from whoever writes the task, and weights fitted to this board when they predict better"
fresh
$B add "Sized" --files lib/z.py --size L --as owner >/dev/null
ok "a task can be added with a size" "$($B estimate T1)" "T1 .* 4.0 units"
$B add "Huge" --files lib/zz.py --size xl --as owner >/dev/null
ok "XL is 8 units" "$($B estimate T2)" "T2 .* 8.0 units"
ok "a size must be S, M, L or XL" "$($B add "Bad" --files lib/zb.py --size Q --as owner 2>&1)" "size is S, M, L or XL"
fresh
hist 20 20 20
ok "with few finished tasks, accuracy says what it needs" "$($B estimate --accuracy)" "needs 8 finished tasks"
hist2() {  # finished tasks: BRIEF_CHARS:ASSERTS:SECONDS each
  j=0; for spec in "$@"; do j=$((j+1))
    c=${spec%%:*}; r=${spec#*:}; a=${r%%:*}; s=${r#*:}
    out=$($B add "Hist $s" --files lib/hh$j.py --brief "$(br $c)" --as owner)
    id=$(printf '%s' "$out" | sed -n 's/^ADDED \(T[0-9]*\).*/\1/p')
    if [ "$a" -gt 0 ]; then
      for k in $(seq 1 $a); do echo "assert True"; done > $T/proj/lib/chk_$id.py
      $B check add $id "it runs" --cmd "python3 lib/chk_$id.py" --as owner >/dev/null
    fi
    printf '%s %s\n' "$id" "$s" >> $T/hist2
  done
  python3 - "$T/db/b.db" "$T/hist2" <<'PY'
import sqlite3, sys, time
con = sqlite3.connect(sys.argv[1]); t0 = time.time() - 100000
for k, line in enumerate(open(sys.argv[2])):
    tid, s = line.split()
    con.execute("insert into events(ts,actor,kind,task,detail) values(?,?,?,?,?)", (t0 + k * 1000, "H", "claim", tid, "{}"))
    con.execute("insert into events(ts,actor,kind,task,detail) values(?,?,?,?,?)", (t0 + k * 1000 + float(s), "H", "submit", tid, "{}"))
    con.execute("update tasks set status='done' where id=?", (tid,))
con.commit()
PY
  rm -f $T/hist2
}
fresh
hist2 4800:0:72 4800:0:72 4800:0:72 4800:0:72 4800:0:72 4800:0:72 4800:0:72 4800:0:72 4800:0:72 4800:0:72
acc=$($B estimate --accuracy)
ok "accuracy compares the formula, fitted weights and the median" "$acc" "every task = median"
ok "the formula stays in use when it predicts as well" "$acc" "board formula .*<- in use"
fresh
hist2 2000:0:15 2000:0:16 2000:0:14 2000:0:15 2000:0:15 2000:0:16 50:10:90 50:10:88 50:10:92 50:10:90 50:10:91 50:10:89
acc=$($B estimate --accuracy)
ok "when this board's tasks do not follow the formula, the fitted weights win" "$acc" "fitted to this board .*<- in use"
ok "... and the header says so" "$($B estimate | head -1)" "fitted to this board"
$B add "New long" --files lib/nl.py --brief "$(br 2000)" --as owner >/dev/null
out=$($B add "New short" --files lib/ns.py --brief "$(br 50)" --as owner)
id=$(printf '%s' "$out" | sed -n 's/^ADDED \(T[0-9]*\).*/\1/p')
for k in $(seq 1 10); do echo "assert True"; done > $T/proj/lib/chk_$id.py
$B check add $id "it runs" --cmd "python3 lib/chk_$id.py" --as owner >/dev/null
sl=$($B estimate T13 | sed -n 's/.*~ *\([0-9]*\) s.*/\1/p'); ss=$($B estimate $id | sed -n 's/.*~ *\([0-9]*\) s.*/\1/p')
ok "a short task with many asserts is now estimated longer than a long brief" "$([ "$ss" -gt "$sl" ] && echo yes || echo "no: $ss vs $sl")" "^yes$"

echo "== split work: one review of both parts, by a third agent when one is here, else by an author with a warning"
splitjob() {  # team $1; A1 gets T1 (two files) and splits lib/s/b.py off to A2; both parts are submitted
  fresh
  $B add "Two parts" --files lib/s/a.py,lib/s/b.py --as owner >/dev/null
  $B setting agents $1 --as owner >/dev/null
  $B wait --timeout 3 --as A1 >/dev/null
  $B split T1 --piece 'files=lib/s/a.py;provides=f' --piece 'files=lib/s/b.py;provides=g' --to A2 --as A1 >/dev/null
  $B wait --timeout 3 --as A2 >/dev/null
  mkdir -p $T/proj/lib/s; echo 'def f(): return 1' > $T/proj/lib/s/a.py; echo 'def g(): return 2' > $T/proj/lib/s/b.py
  $B submit T1 --how x --result y --as A1 >/dev/null 2>&1
}
splitjob A1,A2,A3
$B status --as A3 >/dev/null 2>&1  # A3 is here, with nothing in hand
out=$($B submit T2 --how x --result y --as A2 2>&1)
no "an author does not review split work while a third agent is here" "$out" "REVIEWING"
no "... not even the other author's part" "$($B wait --timeout 3 --as A1)" "REVIEWING"
out=$($B wait --timeout 3 --as A3)
ok "the third agent reviews both parts in one review" "$out" "REVIEWING module W-A1: T1, T2, written by A1, A2"
no "... with no warning" "$out" "WARNING"
splitjob A1,A2,A3
$B status --as A3 >/dev/null 2>&1
$B submit T2 --how x --result y --as A2 >/dev/null 2>&1
python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update tasks set stage_at=? where status='review'\", (time.time()-40,)); c.commit()"
out=$($B wait --timeout 3 --as A1)
ok "nobody else took it within 30 s: an author reviews all of it" "$out" "REVIEWING module W-A1: T1, T2"
ok "... with a warning that is recorded" "$out" "WARNING: A1 reviews module W-A1 including its own work"
ok "... saying why" "$out" "A3 did not take it within 30 s"
ok "the author can pass it" "$($B pass W-A1 --close --as A1 2>&1)" "PASSED\|passed\|DONE\|done"
splitjob A1,A2
out=$($B submit T2 --how x --result y --as A2 2>&1)
ok "with no third agent, the author who is free first reviews it at once" "$out" "REVIEWING module W-A1: T1, T2"
ok "... with the warning" "$out" "because no third agent is here"
splitjob A1,A2,A3
$B status --as A3 >/dev/null 2>&1
python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update agents set last_seen=? where name='A3'\", (time.time()-660,)); c.commit()"
out=$($B submit T2 --how x --result y --as A2 2>&1)
ok "an agent away for 10 minutes does not count as here" "$out" "REVIEWING module W-A1: T1, T2"
out=$($B status --full --as owner)
ok "status tags each agent: away" "$out" "A3 (away"
ok "... active (on a task or a review)" "$out" "A2 (active"
ok "... idle (here, nothing in hand)" "$out" "A1 (idle"

echo "== kept history: reset-board keeps how fast tasks went, so the next board does not start from the 12 s guess"
fresh
hist 6 6 6 6 6 6
$B admin reset-board --yes >/dev/null
out=$($B estimate | head -1)
ok "after a reset the board starts from the kept speed, not the 12 s default" "$out" "1 unit = 6 s"
ok "... and says where it comes from" "$out" "6 tasks kept from earlier boards"
hist 12
ok "the new board's own tasks count at once (the kept speed weighs as one task)" "$($B estimate | head -1)" "1 unit = 9 s"
$B admin reset-board --yes >/dev/null
ok "a second reset keeps both boards' tasks" "$($B estimate | head -1)" "7 tasks kept from earlier boards"
fresh
ok "a board with nothing kept still starts from the default" "$($B estimate | head -1)" "1 unit = 12 s, default"

echo "== work still running raises the unit: a task far past its estimate proves the unit is too small"
fresh
$B add "Slow" --files lib/s1.py --brief "$(br 400)" --as owner >/dev/null
$B add "Next" --files lib/s2.py --brief "$(br 400)" --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
claimed_ago() { python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update tasks set claimed_at=? where id='$1'\", (time.time()-$2,)); c.commit()"; }
claimed_ago T1 30
no "a task 30 s in says nothing yet" "$($B estimate | head -1)" "running"
claimed_ago T1 240
out=$($B estimate)
ok "a task 240 s into a 2-unit estimate makes the unit at least 120 s" "$(echo "$out" | head -1)" "1 unit = 120 s"
ok "... and the header says why" "$(echo "$out" | head -1)" "work still running shows at least 120 s"
ok "... so the next task's estimate grows with it" "$(echo "$out" | grep '^  T2')" "~ 240 s"
python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update agents set last_seen=? where name='A1'\", (time.time()-720,)); c.commit()"
no "an agent that is away (maybe dropped) does not raise it" "$($B estimate | head -1)" "running"

echo "== the estimate at claim, and a split offer for a big task"
fresh
$B add "Small" --files lib/s.py --brief "$(br 400)" --as owner >/dev/null
out=$($B claim T1 --as A1)
ok "the claim shows the task's estimate and how hard it is" "$out" "effort: about 24 s (easy)"
fresh
br 2000 > $T/proj/lib/spec.md
$B add "Big" --files lib/b1.py,lib/b2.py --brief "$(br 2000)" --ctx lib/spec.md --as owner >/dev/null
out=$($B claim T1 --as A1)
ok "a big task shows as hard" "$out" "effort: about 1[2-9][0-9] s (hard)"
no "... but with nobody else here there is no split offer" "$out" "SPLIT IT?"
fresh
br 2000 > $T/proj/lib/spec.md
$B add "Big" --files lib/b1.py,lib/b2.py --brief "$(br 2000)" --ctx lib/spec.md --as owner >/dev/null
$B add "Other" --files lib/o.py --brief "$(br 400)" --as owner >/dev/null
$B claim T2 --as A2 >/dev/null
out=$($B claim T1 --as A1)
ok "with another agent here, a big task with several files offers a split before it is started" "$out" "SPLIT IT? T1 is hard"
ok "... with the command, written for its files" "$out" "board split T1 --piece \"files=lib/b1.py"
ok "the brief shows the offer too" "$($B brief --as A1)" "SPLIT IT? T1"
out=$($B split T1 --piece "files=lib/b1.py;provides=f" --piece "files=lib/b2.py;provides=g" --as A1 2>&1)
ok "split at claim gives the piece to the agent free soonest, even when none is idle" "$out" "goes to A2"
ok "... and the piece has its own estimate in its brief" "$($B brief T3)" "effort: about"
fresh
br 2000 > $T/proj/lib/spec.md
$B add "Big one file" --files lib/b1.py --brief "$(br 2000)" --ctx lib/spec.md --as owner >/dev/null
$B status --as A2 >/dev/null
no "a big task with one file is not offered a split (pieces need their own files)" "$($B claim T1 --as A1)" "SPLIT IT?"

echo "== split pieces go first, and a split parent waits for its pieces"
fresh
$B setting auto_balance off --as owner >/dev/null
$B add "Big" --files lib/p1.py,lib/p2.py --brief "$(br 400)" --as owner >/dev/null
$B add "Later 1" --files lib/l1.py --brief "$(br 400)" --as owner >/dev/null
$B add "Later 2" --files lib/l2.py --brief "$(br 400)" --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
$B split T1 --piece "files=lib/p1.py;provides=f" --piece "files=lib/p2.py;provides=g" --to A2 --as A1 >/dev/null
$B wait --timeout 3 --as A2 >/dev/null
ok "a split piece comes before its agent's other ready work (its parent waits on it)" "$($B status)" "T4 IN PROGRESS (A2"
echo 'def f(): return 1' > $T/proj/lib/p1.py
$B submit T1 --result "my part" --as A1 >/dev/null 2>&1
out=$($B wait --timeout 3 --as A3 2>&1)
no "a split parent submitted before its pieces is not offered for review" "$out" "reviewing T1"
echo 'def g(): return 2' > $T/proj/lib/p2.py
$B submit T4 --result "piece" --as A2 >/dev/null 2>&1
ok "... and it goes to review once every piece is submitted" "$($B status --full)" "T1  TESTING"

echo "== the only agent here: the board says so, and a sub-agent may review its work"
alonejob() {  # A1 gets T1, A2 gets T2; A2 was here once (two families exist) but left 12 minutes ago; A1 writes T1
  fresh
  $B add "One" --files lib/o1.py --brief "$(br 2000)" --as owner >/dev/null
  $B add "Two" --files lib/o2.py --brief "$(br 2000)" --as owner >/dev/null
  $B setting agents A1,A2 --as owner >/dev/null
  $B estimate --as A2 >/dev/null 2>&1
  python3 -c "import sqlite3,time; c=sqlite3.connect('$T/db/b.db'); c.execute(\"update agents set last_seen=? where name='A2'\", (time.time()-720,)); c.commit()"
  $B wait --timeout 3 --as A1 >/dev/null
  echo 'x = 1' > $T/proj/lib/o1.py
}
alonejob
out=$($B submit W-A1 --how x --result y --as A1 2>&1)
ok "the only agent here is told so" "$out" "ONLY YOU ARE HERE: you are the only active agent (A2 away)"
ok "... with the way out for its review: a sub-agent" "$out" "board test W-A1 --as A1.1"
ok "... and the work that waits for the away agent" "$out" "A2's work (T2) waits for A2"
out=$($B wait --timeout 3 --as A1)
ok "board wait says it at once instead of waiting" "$out" "ONLY YOU ARE HERE"
out=$($B wait --timeout 3 --as A1.1)
ok "the sub-agent reviews the module" "$out" "REVIEWING module W-A1: T1"
ok "... with a recorded warning" "$out" "allowed because no other agent is here"
alonejob
$B status --as A2 >/dev/null 2>&1  # A2 is here (and takes T2)
out=$($B submit W-A1 --how x --result y --as A1 2>&1)
no "with another agent here, nothing is said" "$out" "ONLY YOU ARE HERE"
ok "... and a sub-agent may not review its own family's work" "$($B test W-A1 --as A1.1 2>&1)" "REFUSED"

echo "== fewer turns: submit runs the checks, so there is no board try before it"
fresh
for i in 1 2 3 4; do $B add "Job $i" --files lib/f$i.py --as owner >/dev/null; done
$B check add T1 "the file exists" --cmd "test -f lib/f1.py" --as owner >/dev/null
$B setting agents A1,A2 --as owner >/dev/null
out=$($B wait --timeout 3 --as A1)
ok "a round says: write, then submit" "$out" "Write them all, then: board submit W-A1 --wait"
ok "and that submit runs the checks" "$out" "submit runs every check first"
no "it no longer asks for board try first" "$out" "board try"
out=$($B submit W-A1 --how "x" --result "y" --as A1 2>&1)
ok "a failing check still stops the submit and says which" "$out" "T1 check 1 FAIL"
ok "nothing is submitted" "$out" "nothing was submitted"
fresh
$B add "Solo" --files lib/s.py --as owner >/dev/null
out=$($B wait --timeout 3 --as A1)
ok "one task: work it, then submit" "$out" "CONTINUE: you are on T1. Do not ask the owner. Work it, then board submit"
no "one task: no board try first" "$out" "board try"
fresh
$B add "Module" --files lib/m.py,tests/test_m.py --as owner >/dev/null
out=$($B wait --timeout 3 --as A1)
ok "a task with several files: all of them in one step, not file by file" "$out" "CONTINUE: you are on T1.*Write all 2 files in one call.*then board submit"
mkdir -p $T/proj/lib $T/proj/tests; echo "A = 1" > $T/proj/lib/m.py; echo "B = 1" > $T/proj/tests/test_m.py
$B submit T1 --how x --result y --as A1 >/dev/null; $B test T1 --as A2 >/dev/null; $B fail T1 --reason "wrong" --as A2 >/dev/null
no "a failed task is mended, not written again" "$($B status --as A1)" "Write all 2 files"
out=$($B prompt --as A1)
ok "the agent prompt says submit runs the code and the checks" "$out" "board submit loads and starts your code"
no "the agent prompt no longer asks for board try first" "$out" "Check your work with: board try"

echo "== a review already under way is shown again, not refused"
fresh
mkdir -p $T/proj/lib/m1
$B module add M1 --paths lib/m1/ --as owner >/dev/null
$B add "f1" --files lib/m1/f1.py --module M1 --as owner >/dev/null
$B add "loose" --files lib/l.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
printf 'x = 1\n' > $T/proj/lib/m1/f1.py
BOARD_AUTO_NEXT=0 $B submit T1 --how x --result y --as A1 >/dev/null
$B test M1 --as A2 >/dev/null
out=$($B test M1 --as A2)
no "testing the module you already review is not refused" "$out" "REFUSED"
ok "... it shows the review again" "$out" "REVIEWING module M1 (already yours): T1"
ok "... with the review sheet" "$out" "board pass"
no "testing the same task id again is not refused" "$($B test T1 --as A2)" "REFUSED"
out=$($B test T2 --as A2)
ok "asking for other work says what you are reviewing" "$out" "you are already reviewing module M1 (T1)"
ok "... and how to finish it" "$out" "board pass M1"

echo "== the owner takes a task over: claim --force"
fresh
$B add "one" --files lib/a.py --as owner >/dev/null
$B add "two" --files lib/b.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
ok "an agent cannot use claim --force" "$($B claim T1 --force --as A2)" "owner-only"
out=$($B claim T1 --force --as owner)
ok "the owner takes over an agent's task in one step" "$out" "laimed T1"
ok "... and holds it now" "$(python3 -c "import sqlite3; print(sqlite3.connect('$T/db/b.db').execute(\"select owner, status from tasks where id='T1'\").fetchone())")" "('owner', 'claimed')"
$B release T1 --as owner >/dev/null
ok "claim --force with --owner on a free task is a normal claim" "$($B claim T2 --force --owner)" "laimed T2"

echo "== review sheet: when the diffs overflow, every file still shows its start, and the reviewer reads diffs, not files"
fresh
mkdir -p $T/proj/lib/rv
$B module add RV --paths lib/rv/ --as owner >/dev/null
$B add "big one" --module RV --files lib/rv/big.py --as owner >/dev/null
$B add "small one" --module RV --files lib/rv/small.py --as owner >/dev/null
echo 'BIG = 0' > $T/proj/lib/rv/big.py; echo 'SMALL = 0' > $T/proj/lib/rv/small.py  # modified files keep their diffs
$B claim RV --as A1 >/dev/null
python3 -c "print('\n'.join('BIG_%03d = %d' % (i, i) for i in range(300)))" > $T/proj/lib/rv/big.py
python3 -c "print('\n'.join('SMALL_%03d = %d' % (i, i) for i in range(300)))" > $T/proj/lib/rv/small.py
out=$(BOARD_REVIEW_DIFF_CHARS=2000 $B submit RV --how x --result y --as A1 >/dev/null 2>&1; BOARD_REVIEW_DIFF_CHARS=2000 $B test RV --as A2 2>&1)
ok "the first file's diff starts" "$out" "+BIG_000 = 0"
ok "the second file's diff starts too (the budget is shared, not spent on the first file)" "$out" "+SMALL_000 = 0"
no "the budget holds: the end of the first file is not shown" "$out" "+BIG_299"
ok "a cut file says how much is left and how to see it" "$out" "more lines: board diff TRV1 lib/rv/big.py"
ok "the note says the checks ran on the full code" "$out" "checks above ran on the full code"
ok "... and asks for diffs, not whole files" "$out" "do not print whole files"

echo "== review sheet: a new file is shown as an outline, the board's own output is not news, and news is per module"
fresh
mkdir -p $T/proj/lib/nw $T/proj/dash
export BOARD_OUT=$T/proj/dash  # the board's dashboard inside the project, as on the live install
$B module add NW --paths lib/nw/ --as owner >/dev/null
$B add "parser" --module NW --files lib/nw/parse.py --as owner >/dev/null
$B add "helper" --module NW --files lib/nw/help.js --as owner >/dev/null
$B claim NW --as A1 >/dev/null
$B status --as A2 >/dev/null 2>&1  # A2 is on the board before the news
cat > $T/proj/lib/nw/parse.py <<'PY'
"""A tiny parser."""
LIMIT = 10


class Parser:
    """Parses one line at a time."""

    def feed(self, line, strict=False):
        body_marker_one = line.strip()
        return body_marker_one


def parse(text):
    """Parse all of text."""
    body_marker_two = [Parser().feed(x) for x in text.splitlines()]
    return body_marker_two
PY
cat > $T/proj/lib/nw/help.js <<'JS'
export function helpText(name) {
  const body_marker_three = "hi " + name;
  return body_marker_three;
}
JS
news=$($B submit NW --how x --result "parser and helper" --as A1 >/dev/null 2>&1; $B status --as A2 2>&1)
ok "news groups a module's tasks into one line" "$news" "A1 SUBMITTED module NW: TNW1, TNW2"
ok "... only one SUBMITTED line" "$(printf '%s\n' "$news" | grep -c 'SUBMITTED')" "^1$"
out=$(BOARD_REVIEW_FULL_LINES=3 $B test NW --as A2 2>&1)  # a low limit: these small files get outlines
ok "a new file shows its outline: classes" "$out" "L5 *class Parser: *Parses one line at a time."
ok "... methods with their arguments" "$out" "L8 *def feed(self, line, strict=False)"
ok "... functions with their docstring" "$out" "L13 *def parse(text): *Parse all of text."
ok "... the module docstring" "$out" "L1 *\"\"\"A tiny parser.\"\"\""
ok "... and functions in other languages" "$out" "L1 *export function helpText(name)"
no "the body is not printed" "$out" "body_marker"
ok "the outline says how to see the whole file" "$out" "full code: board diff TNW1 lib/nw/parse.py"
no "the board's own output folder is not listed as an undeclared change" "$out" "undeclared dash/"
news=$($B status --as A1 2>&1)
ok "the reviewer's TESTING news is one line per module" "$(printf '%s\n' "$news" | grep -c 'is TESTING')" "^1$"
ok "... naming the module and its tasks" "$news" "A2 is TESTING module NW: TNW1, TNW2"
export BOARD_OUT=$T/out


echo "== review sheet: a new file of up to 150 lines is shown whole (2026-12-08, bench run 1)"
fresh
mkdir -p $T/proj/lib/nw
$B module add NW --paths lib/nw/ --as owner >/dev/null
$B add "parser" --module NW --files lib/nw/parse.py --as owner >/dev/null
$B claim NW --as A1 >/dev/null
printf '"""Small."""\n\ndef parse(text):\n    body_marker_small = text.split()\n    return body_marker_small\n' > $T/proj/lib/nw/parse.py
$B submit NW --how x --result "parser" --as A1 >/dev/null 2>&1
out=$($B test NW --as A2 2>&1)
ok "a small new file is shown whole" "$out" "body_marker_small = text.split()"
no "... not as an outline" "$out" "full code: board diff"
no "the reviewer is not told to judge from outlines" "$out" "judge from them"
echo "== the three-point estimate: median and 9-in-10 time from the board's own finished tasks (2026-12-08)"
fresh
hist 4 6 8 10 14 18 24
$B add "Seven only" --files lib/n0.py --size S --as owner >/dev/null
no "with 7 finished tasks there is no 9-in-10 time yet" "$($B brief T8)" "9 in 10 within"
fresh
hist 4 6 8 10 14 18 24 30
$B add "Next small" --files lib/n1.py --size S --as owner >/dev/null
$B add "Next large" --files lib/n2.py,lib/n3.py --size L --as owner >/dev/null
$B add "Next huge" --files lib/n4.py,lib/n5.py --size XL --as owner >/dev/null
ok "with 8 finished tasks a small task gets a median and a 9-in-10 time" "$($B brief T9)" "^effort: about [0-9]* s, 9 in 10 within [0-9]* s (easy)$"
ok "a large task whose 9-in-10 time passes 2 minutes is hard even with a median under it" "$($B brief T10)" "^effort: about [0-9][0-9] s, 9 in 10 within [0-9]* s (hard)$"
ok "an XL task is hard though the board never saw one (the measured size scale is the prior)" "$($B brief T11)" "^effort: about [1-9][0-9][0-9] s, 9 in 10 within [0-9]* s (hard)$"
ok "board estimate shows the same median and 9-in-10 time as the brief" "$($B estimate T11)" "~ *$($B brief T11 | sed -n 's/^effort: about \([0-9]*\) s,.*/\1/p') s (9 in 10 within $($B brief T11 | sed -n 's/.*9 in 10 within \([0-9]*\) s.*/\1/p') s)"
$B add "Long spec" --files lib/n6.py --brief "$(br 8000)" --as owner >/dev/null
ok "a long spec still counts when no finished task had one (the formula is the prior)" "$($B brief T12)" "(hard)$"
units_of() { $B estimate | sed -n "s/^  $1 .* \([0-9.]*\) units.*/\1/p"; }
ok "dealing sees the XL task as more work than the S one" "$(python3 -c "print('yes' if float('$(units_of T11)') > 5 * float('$(units_of T9)') else 'no')")" "^yes$"

echo "== the module correction: a module's run of slow tasks moves its estimates; one lucky task barely does (2026-12-08)"
fresh
hist 3 9 10 11 12 9 10 11 40 42 44 46
$B add "Neither" --files lib/c.py --as owner >/dev/null
$B module add A --paths lib/a/ --as owner >/dev/null
$B module add B --paths lib/b/ --as owner >/dev/null
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); c.execute(sys.argv[1]); c.commit()" "$1"; }
sql "UPDATE tasks SET module='A' WHERE title IN ('Hist 9','Hist 10','Hist 11','Hist 12')"
sql "UPDATE tasks SET module='B' WHERE title='Hist 1'"
$B add "In A" --files lib/a/x.py --module A --as owner >/dev/null
$B add "In B" --files lib/b/x.py --module B --as owner >/dev/null
med() { $B brief "$1" | sed -n 's/^effort: about \([0-9]*\) s,.*/\1/p'; }
a=$(med TA1); b=$(med TB1); n=$(med T13)
ok "four slow tasks in module A raise A's estimate well above the rest ($a s vs $n s)" "$(python3 -c "print('yes' if $a > 1.4 * $n else 'no')")" "^yes$"
ok "one task 4x faster than usual in module B moves B's estimate by less than a third ($b s vs $n s)" "$(python3 -c "print('yes' if $b > 0.67 * $n else 'no')")" "^yes$"


echo "== a forgotten dependency is spotted at submit (2026-12-09)"
fresh
$B add "Combat" --files lib/combat.py --as owner >/dev/null
$B add "Game" --files lib/game.py --as owner >/dev/null
$B add "Menu" --files lib/menu.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null; $B claim T2 --as A2 >/dev/null; $B claim T3 --as A3 >/dev/null
sleep 1
printf 'from lib import combat\n' > $T/proj/lib/game.py
out=$($B submit T2 --result "game" --as A2)
ok "an import of an unfinished task's file is refused" "$out" "lib/game.py imports combat, which T1 makes"
ok "... it says nothing was submitted and what to do" "$out" "Nothing was submitted.*board wait"
ok "... the task stays with its agent" "$($B status --as A2)" "T2"
printf 'from . import combat\n' > $T/proj/lib/game.py
ok "a relative import is spotted too" "$($B submit T2 --result "game" --as A2)" "imports combat, which T1 makes"
printf 'import os\nimport json\n' > $T/proj/lib/menu.py
no "imports of no task's file are fine" "$($B submit T3 --result "menu" --as A3)" "which T[0-9]* makes"
printf 'from lib import game\n' > $T/proj/lib/combat.py
printf 'from lib import combat\n' > $T/proj/lib/game.py
ok "two tasks that import each other: the owner is told to join them" "$($B submit T2 --result "game" --as A2)" "import each other"
printf 'def hit():\n    return 1\n' > $T/proj/lib/combat.py
$B submit T1 --result "combat" --as A1 >/dev/null
$B done T1 --force --as owner >/dev/null
no "once the file's task is done the import is fine" "$($B submit T2 --result "game" --as A2)" "which T1 makes"
$B add "Combat rework" --files lib/combat.py --as owner >/dev/null
$B add "Shop" --files lib/shop.py --as owner >/dev/null
$B claim T4 --as A1 >/dev/null; $B claim T5 --as A3 >/dev/null
sleep 1; printf 'from lib import combat\n' > $T/proj/lib/shop.py
no "a file a done task already made is in main: a rework of it does not block importers" "$($B submit T5 --result "shop" --as A3)" "which T4 makes"
echo

echo "== needs mean merged: a task waits until what it needs is done, in its own module too (2026-12-09)"
fresh; export BOARD_AUTO_NEXT=0
mkdir -p $T/proj/lib/m $T/proj/lib/c
$B module add M --paths lib/m/ --as owner >/dev/null
$B module add C --paths lib/c/ --as owner >/dev/null
$B add "Items" --module M --files lib/m/items.py --as owner >/dev/null
$B add "Player" --module M --needs TM1 --files lib/m/player.py --as owner >/dev/null
$B add "Map" --module M --files lib/m/map.py --as owner >/dev/null
$B add "Loot" --module M --files lib/m/loot.py --as owner >/dev/null
$B add "Shop" --module M --files lib/m/shop.py --as owner >/dev/null
$B claim TM1 --as A1 >/dev/null; printf 'ITEMS = 1\n' > $T/proj/lib/m/items.py
$B submit TM1 --result "items" --as A1 >/dev/null
ok "a need still in review is not met, even inside its module" "$($B status --full --as owner)" "TM2.*WAITING"
ok "... so the task cannot be claimed yet" "$($B claim TM2 --as A2)" "REFUSED"
$B claim TM3 --as A2 >/dev/null; sleep 1; printf 'from lib.m import items\n' > $T/proj/lib/m/map.py
ok "importing a same-module file still in review is refused at submit" "$($B submit TM3 --result "map" --as A2)" "lib/m/map.py imports items, which TM1 makes (in review"
$B release TM3 --as A2 >/dev/null
$B claim TM4 --as A3 >/dev/null; sleep 1; printf 'from lib.m import shop\n' > $T/proj/lib/m/loot.py
out=$($B submit TM4 --result "loot" --as A3)
ok "a needed file nobody is making: the agent is told to take that task first" "$out" "nobody has taken TM5.*board release TM4.*board claim TM5"
$B release TM4 --as A3 >/dev/null
$B add "Part a" --module C --files lib/c/a.py --as owner >/dev/null
$B add "Part b" --module C --files lib/c/b.py --as owner >/dev/null
$B add "Part c" --module C --files lib/c/c.py --as owner >/dev/null
$B claim TC1 --as A1 >/dev/null; $B claim TC2 --as A2 >/dev/null; $B claim TC3 --as A3 >/dev/null; sleep 1
printf 'from lib.c import b\n' > $T/proj/lib/c/a.py
printf 'from lib.c import c\n' > $T/proj/lib/c/b.py
printf 'from lib.c import a\n' > $T/proj/lib/c/c.py
out=$($B submit TC1 --result "a" --as A1)
ok "three tasks importing one another in a circle are spotted" "$out" "in a circle"
ok "... and the owner is told to join all three" "$out" "join TC1, TC2 and TC3 into one task"
$B release TC1 --as A1 >/dev/null
$B done TM1 --force --as owner >/dev/null
ok "once the need is done (merged) the task can be claimed" "$($B claim TM2 --as A1)" "Claimed TM2"
unset BOARD_AUTO_NEXT

echo "== a wrong check: the agent disputes it, the owner decides; a stuck task is shown to the owner (2026-12-09)"
fresh; export BOARD_AUTO_NEXT=0
$B add "Levels" --files lib/lv.py --as owner >/dev/null
$B check add T1 "two levels" --cmd "false" --as owner >/dev/null
$B claim T1 --as A1 >/dev/null; printf 'x = 1\n' > $T/proj/lib/lv.py
for i in 1 2 3; do $B submit T1 --result r --as A1 >/dev/null 2>&1; done
out=$($B submit T1 --result r --as A1 2>&1)
ok "a failed submit says how to dispute a wrong check" "$out" "board check dispute T1 1"
ok "a check failing again and again shows the owner a stuck task" "$($B status --as owner)" "STUCK: T1 check 1 failed 4 times in a row (A1)"
ok "a dispute needs a reason" "$($B check dispute T1 1 --as A1)" "REFUSED"
ok "only the task's agent disputes its checks" "$($B check dispute T1 1 wrong --as A2)" "REFUSED"
out=$($B check dispute T1 1 "gain_xp(45) gives 1 level by the spec" --as A1)
ok "a dispute is recorded and the agent is told not to bend its code" "$out" "do not change your code to fit"
st=$($B status --as owner)
ok "the owner sees the dispute with its reason" "$st" "DISPUTED: T1 check 1 (A1): gain_xp(45) gives 1 level"
ok "... and the commands to decide" "$st" "board check keep T1 1 --owner"
ok "only the owner keeps a check" "$($B check keep T1 1 --as A1)" "owner-only"
ok "keeping the check closes the dispute" "$($B check keep T1 1 --as owner)" "kept"
no "... it leaves the owner's status" "$($B status --as owner)" "DISPUTED"
$B check dispute T1 1 "still wrong" --as A1 >/dev/null
$B check remove T1 1 --as owner >/dev/null
st=$($B status --as owner)
no "removing the check closes its dispute" "$st" "DISPUTED"
no "... and its stuck line" "$st" "STUCK"
$B check add T1 "fine" --cmd "true" --as owner >/dev/null
$B submit T1 --result r --as A1 >/dev/null 2>&1
ok "the review sheet says to fail code bent to fit a check" "$($B test T1 --as A2)" "fail code that only exists to pass a check"
unset BOARD_AUTO_NEXT

echo "== a disputed check does not hold back its module's review (run 7, 2026-12-15)"
# TW2's check needs TW1's code, which only lands once TW1's review merges it, while the module's review waits for
# TW2: each waits for the other. The dispute says the check cannot pass yet, so the review goes ahead.
fresh; export BOARD_AUTO_NEXT=0
mkdir -p $T/proj/lib/w
$B module add W --paths lib/w/ --as owner >/dev/null
$B add "Map" --module W --files lib/w/map.py --as owner >/dev/null
$B add "Path" --module W --files lib/w/path.py --as owner >/dev/null
$B check add TW2 "path finds the map" --cmd "false" --as owner >/dev/null
$B claim TW1 --as A1 >/dev/null; printf 'M = 1\n' > $T/proj/lib/w/map.py
$B submit TW1 --result "map" --as A1 >/dev/null
$B claim TW2 --as A2 >/dev/null; printf 'P = 1\n' > $T/proj/lib/w/path.py
$B submit TW2 --result "path" --as A2 >/dev/null 2>&1
ok "a task still being worked on holds back its module's review" "$($B test W --as A3)" "not ready for review yet: still open TW2"
$B check dispute TW2 1 "it imports lib/w/map.py, which is TW1's and only lands once TW1 is reviewed" --as A2 >/dev/null
no "with its check disputed, the module's review is offered to a free agent" "$($B wait --timeout 4 --as A3)" "Still nothing for you"
no "... and the free agent can take it" "$($B test W --as A3)" "REFUSED"
no "... the disputed task is not part of that review" "$($B status --full --as owner)" "TW2 .*TESTING"
unset BOARD_AUTO_NEXT

echo "== fewer turns: wait with work in hand, failing test shown (2026-12-17, bench run 9)"
fresh
$B add "Command line" --files lib/a.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
out=$($B wait --timeout 3 --as A1 2>&1)
ok "wait for an agent already on a task says so at once" "$out" "YOU ARE ON T1"
ok "... with the task's brief" "$out" "BRIEF T1"
ok "... and how to finish it" "$out" "board submit T1"
mkdir -p $T/proj/tests
cat > $T/proj/tests/test_x.py <<'EOF'
import unittest
class T(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(1, 1)
    def test_bad(self):
        self.assertEqual(sum([2, 2]), 5)
EOF
$B check add T1 "tests pass" --cmd "python3 -m unittest discover -s tests" --as owner >/dev/null
$B check approve T1 1 --as owner >/dev/null
out=$($B submit T1 --how x --result y --as A1 2>&1)
ok "a failed check names the failing test" "$out" "FAIL: test_bad"
ok "... and shows its assertion" "$out" "AssertionError: 4 != 5"
ok "... the summary line stays" "$out" "check 1 FAIL (exit 1"
fresh
printf 'def b():\n    return 2\n' > $T/proj/lib/b.py
$B add "First" --files lib/a.py --as owner >/dev/null
$B add "Second" --files lib/b.py --as owner >/dev/null
$B claim T1 --as A1 >/dev/null
out=$($B submit T1 --how x --result y --wait --as A1 2>&1)
ok "submit --wait hands over the next task" "$out" "BRIEF T2"
ok "... and prints its brief only once" "$(printf '%s\n' "$out" | grep -c 'BRIEF T2')" "^1$"
echo "FAILED CHECKS: $FAILS"
rm -rf $T
[ $FAILS -eq 0 ]
