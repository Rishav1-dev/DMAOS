#!/bin/sh
# The tripwire (setup/meltdown.py) on a real installed board: on by default, quiet during normal work, one breach
# locks everything, and only the owner's credential unlocks it. Installs a board, so only in a throwaway container:
#   docker run --rm --init --network none --entrypoint sh -v "$PWD:/src:ro" IMAGE /src/tests/test_meltdown.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; FROM="$(cd "$HERE/.." && pwd)"
E=/etc/dmaos; DB=/var/lib/board/board.db; LOG=/var/log/dmaos/boardd.log; W=/tmp/meltdown-test; F=0
if [ "$(id -u)" != 0 ] || [ ! -e /.dockerenv ] || [ -e $E/board.env ] || ! command -v setpriv >/dev/null; then
  echo "SKIP: needs root in a fresh throwaway container"; exit 0; fi
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -6; F=$((F+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -6; F=$((F+1)); else echo "PASS  $1"; fi; }
A1() { runuser -u agent1 -- board "$@" 2>&1; }
A2() { runuser -u agent2 -- board "$@" 2>&1; }
OWNER() { BOARD_OWNER_ID=$OWN board "$@" --as owner 2>&1; }
SQL() { python3 -c "import sqlite3, sys, time
c = sqlite3.connect('$DB', timeout=9); c.execute(sys.argv[1], [time.time() if x == 'NOW' else x for x in sys.argv[2:]]); c.commit()" "$@"; }
state() { if [ -e $E/LOCKDOWN ]; then echo LOCKED; else echo open; fi; }
wait_lock() { i=0; while [ $i -lt 40 ] && [ ! -e $E/LOCKDOWN ]; do sleep 0.1; i=$((i+1)); done; }
why() { python3 -c "import json; print(json.load(open('$E/LOCKDOWN'))['reason'])" 2>&1; }
unlock() { OWNER meltdown clear; sleep 0.8; }
CALL="import json, socket, struct, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(5)
try:
    s.connect(sys.argv[1]); s.sendall((json.dumps({'argv': ['status'], 'cmd': 'true', 'op': 'ready'}) + '\n').encode()); print(s.recv(4096))
except OSError as e: print(e)"

mkdir -p $W/src /workspace/demo
(cd "$FROM" && tar cf - --exclude=.git --exclude=.rollback --exclude=backups --exclude=launch .) | (cd $W/src && tar xf -)
chown -R root:root $W/src; chmod -R go-w $W/src
{ PROJECT=/workspace/demo sh $W/src/setup/setup.sh install --yes; sh $W/src/setup/setup.sh start --yes; } > $W/install.log 2>&1
OWN=$(sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}' $W/install.log)
ok "a real board runs" "$(A1 whoami)" "Verified"
OWNER setting phase work >/dev/null; OWNER setting claim_unit task >/dev/null

echo; echo "== on by default, and only the owner switches it"
ok "a fresh board is watched" "$(board meltdown status 2>&1)" "Meltdown: on, watching"
ok "an agent cannot switch it off" "$(A1 meltdown off)" "REFUSED"
ok "root without the credential cannot" "$(board meltdown off 2>&1)" "being root is not enough"
ok "root with a wrong one cannot" "$(BOARD_OWNER_ID=aaaaaaaaaaaaaaaaaaaaaa board meltdown off --as owner 2>&1)" "REFUSED"
ok "the owner can" "$(OWNER meltdown off)" "Meltdown: off"
SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW A2 msg "" '{"text": "written by hand"}'; sleep 1
ok "then nothing is watched" "$(state)" "open"
ok "the owner switches it on again" "$(OWNER meltdown on)" "on, watching"
ok "the setting is saved, the other lines stay" "$(tr '\n' ' ' < $E/board.env)" "PROJECT=.*MELTDOWN=on"
ok "its files are for root only" "$(stat -c '%U%a' $E/owner.pub $E/watching | sort -u)" "^root600$"
no "the credential is not on the disk" "$(cat $E/owner.pub $E/board.env $LOG)" "$OWN"
sleep 1; ok "what was there before does not trip it" "$(state)" "open"

echo; echo "== normal work and refused attempts trip nothing"
printf 'x = 1\n' > /workspace/demo/one.py; chown agent1:dmaos /workspace/demo/one.py
OWNER add "Part one" --files one.py --approved >/dev/null
OWNER check add T1 "x is 1" --cmd "python3 -c 'import one; assert one.x == 1'" >/dev/null
A1 claim T1 >/dev/null; A1 submit T1 --how "import it" --result "x is 1" >/dev/null; A2 test T1 >/dev/null
ok "work goes through claim, submit, test and pass" "$(A2 pass T1 --close --example 'import one; print(one.x) => 1')" "MERGED T1"
A1 status --as owner >/dev/null; A1 whoami --as A2 >/dev/null; A1 nonsense >/dev/null; A1 meltdown off >/dev/null; A1 claim T99 >/dev/null
A1 add "Escape ' OR 1=1 -- and <script>alert(1)</script>; \$(id)" >/dev/null; runuser -u agent1 -- cat $E/ids/agent2.id >/dev/null 2>&1
runuser -u agent1 -- python3 -c "import os; os.setuid(0)" 2>/dev/null; board status >/dev/null 2>&1; OWNER status >/dev/null
sleep 1; ok "no lock" "$(state) $(cat $E/meltdown.log 2>/dev/null)" "^open"

echo; echo "== a breach in the shadow of a real command: the same agent, the same kind, another task"
for n in five six; do OWNER add "Part $n" --files $n.py --approved >/dev/null; done
ID() { python3 -c "import sqlite3; print(sqlite3.connect('$DB').execute('SELECT id FROM tasks WHERE title=?', ('Part $1',)).fetchone()[0])"; }
P5=$(ID five); P6=$(ID six)
# shadow WHEN: agent2 passes a real task, and right behind it a review of the other task appears (WHEN seconds before now)
shadow() { printf 'x = 1\n' > /workspace/demo/$2.py; chown agent1:dmaos /workspace/demo/$2.py
  A1 claim "$3" >/dev/null; A1 submit "$3" --how "import it" --result "x is 1" >/dev/null; A2 test "$3" >/dev/null
  python3 - "$1" "$3" "$4" <<'PY'
import sqlite3, subprocess, sys, time
c = sqlite3.connect("/var/lib/board/board.db", timeout=9)
r = subprocess.run(["runuser", "-u", "agent2", "--", "board", "pass", sys.argv[2], "--close"], capture_output=True, text=True)
c.execute("INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)", (time.time() - float(sys.argv[1]), "A2", "pass", sys.argv[3], "{}"))
c.commit(); print(r.stdout)
PY
}
sleep 1; ok "nothing is locked before" "$(state)" "^open"
out=$(shadow 0 five "$P5" "$P6"); wait_lock; ok "(the real pass went through)" "$out" "MERGED $P5\|PASSED $P5"; ok "right after a real pass" "$(state) $(why)" 'LOCKED.*A2 did "pass", but A2 gave no such command'
unlock >/dev/null
out=$(shadow 0.06 six "$P6" "$P5"); wait_lock; ok "(the real pass went through)" "$out" "MERGED $P6\|PASSED $P6"; ok "with a date from inside the real pass" "$(state) $(why)" 'LOCKED.*A2 did "pass", but A2 gave no such command'
unlock >/dev/null

echo; echo "== an unlock makes nothing true that was forged"
echo "== an agent's program with a child that is somebody else"
child() { python3 - "$1" "$2" "$3" <<'EOF_C'
import os, sys, time
user, uid, secs = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])  # the hole itself is played by root: the child is there first, then its parent is the agent
if os.fork():
    os._exit(0)
os.setsid()
kid = os.fork()
if kid == 0:
    if uid:
        os.setgroups([]); os.setresgid(uid, uid, uid); os.setresuid(uid, uid, uid)
    time.sleep(0.05 + secs); os._exit(0)
time.sleep(0.05); os.setgroups([]); os.setresgid(user, user, user); os.setresuid(user, user, user); time.sleep(secs + 0.5)
EOF_C
}
A1=$(id -u agent1); SB=$(id -u sandbox)
child $A1 $SB 6; wait_lock; ok "a child as sandbox locks" "$(why)" "agent1 started another one as sandbox"; unlock >/dev/null
child $A1 0 6; wait_lock; ok "a child as root locks" "$(why)" "agent1 started another one as root"; unlock >/dev/null
n=0; for i in 1 2 3 4 5 6; do child $A1 0 0.15; sleep 1; [ "$(state)" = LOCKED ] && { n=$((n+1)); unlock >/dev/null; }; done
ok "a child that is root for 0.15 s only: seen each time" "$n" "^6$"
now() { python3 -c "import sqlite3; print(sqlite3.connect('$DB').execute('SELECT status FROM tasks WHERE id=?', ('$1',)).fetchone()[0])"; }
sent() { OWNER add "Part $1" --files $1.py --approved >/dev/null; printf 'x = 1\n' > /workspace/demo/$1.py; chown agent1:dmaos /workspace/demo/$1.py
  A1 claim "$(ID $1)" >/dev/null; A1 submit "$(ID $1)" --how "import it" --result "x is 1" >/dev/null; }  # one at a time: who is done gets the next one
sent seven; P7=$(ID seven); python3 - "$P7" <<'PY'
import sqlite3, sys, time  # all at once what the board itself writes for a review
c = sqlite3.connect("/var/lib/board/board.db", timeout=9)
c.execute("INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,'A2','pass',?,'{}')", (time.time(), sys.argv[1]))
c.execute("UPDATE tasks SET status='passed', reviewer='A2' WHERE id=?", (sys.argv[1],)); c.commit()
PY
wait_lock; ok "a whole forged review locks the board, and says of which task" "$(state) $(why)" "LOCKED.*A2 did \"pass\", but A2 gave no such command ($P7)"
unlock >/dev/null; out=$(A2 done "$P7")
no "... after the unlock nobody can finish on it" "$out" "DONE $P7\|MERGED"
ok "... it waits for a real review, and nothing locks again" "$(now "$P7") $(state)" "^review open"
ok "... everybody hears that older news may be false" "$out" "unlocked the board after a break-in"
A2 test "$P7" >/dev/null; ok "... and the real one counts" "$(A2 pass "$P7" --close)" "MERGED $P7"
OWNER module add M8 --paths eight >/dev/null; mkdir -p /workspace/demo/eight; chown agent1:dmaos /workspace/demo/eight; chmod 2775 /workspace/demo/eight
for n in a b; do OWNER add "Part 8$n" --files "eight/$n.py" --module M8 --approved >/dev/null; printf 'x = 1\n' > /workspace/demo/eight/$n.py; chown agent1:dmaos /workspace/demo/eight/$n.py; done
P8=$(ID 8a); P8b=$(ID 8b); for t in "$P8" "$P8b"; do A1 claim "$t" >/dev/null; A1 submit "$t" --how "import it" --result "x is 1" >/dev/null; done
A2 test M8 >/dev/null; A2 fail M8 --tasks "$P8b" --reason "x must be 2" >/dev/null; ok "(real work waits for main: another part of its module failed)" "$(now "$P8")" "^passed"
SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW A1 claim "$P7" '{}'; wait_lock; unlock >/dev/null; A2 status >/dev/null; sleep 0.5
ok "real work that was waiting when the lock came is reviewed again, without an alarm" "$(now "$P8") $(state)" "^review open"
printf 'x = 2\n' > /workspace/demo/eight/b.py; A1 claim "$P8b" >/dev/null; A1 submit "$P8b" --how "import it" --result "x is 2" >/dev/null; A2 test M8 >/dev/null
A2 pass M8 --close > $W/m8.txt; ok "... and then goes to main with the rest" "$(now "$P8") $(now "$P8b") $(state) $(tr '\n' ' ' < $W/m8.txt)" "^done done open.*MERGED"
sent nine; P9=$(ID nine); SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW A2 pass "$P9" '{}'; wait_lock; unlock >/dev/null
SQL "UPDATE tasks SET status='passed', reviewer='A2' WHERE id=?" "$P9"; wait_lock
ok "a forged review from before the unlock does not count later either" "$(state) $(why)" "LOCKED.*$P9 counts as passed, but nobody reviewed it"; unlock >/dev/null
A2 test "$P9" >/dev/null; ok "... a real one does" "$(A2 pass "$P9" --close) $(state)" "MERGED $P9"

echo; echo "== a breach: work in the name of an agent that gave no command"
OWNER remove T2 >/dev/null; OWNER add "Part two" --files two.py --approved >/dev/null
T=$(python3 -c "import sqlite3; print(sqlite3.connect('$DB').execute(\"SELECT id FROM tasks WHERE title='Part two'\").fetchone()[0])")
A1 claim "$T" >/dev/null
runuser -u agent2 -- board wait --timeout 60 > $W/wait.txt 2>&1 & P=$!
sleep 1.5; if kill -0 $P 2>/dev/null; then echo "PASS  (agent2 is waiting for work)"; else echo "FAIL  (agent2 is waiting for work)"; F=$((F+1)); fi
cat $E/ids/*.id > $W/ids; ls $E/ids > $W/names
SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW A2 pass $T '{}'; wait_lock  # agent2 is waiting, so it does have a command running
sleep 1.5; if kill -0 $P 2>/dev/null; then echo "FAIL  the running command is stopped"; F=$((F+1)); kill $P; else echo "PASS  the running command is stopped"; fi
ok "the board locks" "$(state) $(why)" 'LOCKED.*A2 did "pass", but A2 gave no such command'
ok "agents are refused" "$(A1 status)" "REFUSED: the board is locked"
ok "the owner's other commands too" "$(OWNER status)" "MELTDOWN: the board is locked"
S() { setpriv --reuid boardsvc --regid "$(id -g boardsvc)" --init-groups -- python3 -c "$CALL" "$1" 2>&1; }
ok "checks are refused" "$(S /run/dmaos-runner/runner.sock)" "locked"
ok "git is refused" "$(S /run/dmaos-runner/git.sock)" "locked"
ok "the agents' IDs are sealed" "$(ls $E/ids | grep -c '\.id$')" "^0$"
ok "lock, evidence and seal are for root only" "$(stat -c '%U%a' $E/LOCKDOWN $E/meltdown.log $E/sealed.json | sort -u | tr '\n' ' ')" "^root600 $"
ok "the dashboard's copy says locked" "$(cat /var/lib/board/meltdown.json)" '"locked": true'
no "... and is not among the files agents can read" "$(cat /workspace/demo/*.json $W/src/state.json 2>/dev/null)" "gave no such"

echo; echo "== only the owner unlocks it"
ok "an agent cannot" "$(A1 meltdown clear)" "REFUSED"
ok "root cannot" "$(board meltdown clear 2>&1)" "being root is not enough"
rm -f $E/LOCKDOWN; ok "deleting the lock does not help" "$(A1 status)" "REFUSED"
wait_lock; ok "... it comes back" "$(why)" "deleted by hand"
board service restart --yes >/dev/null 2>&1; sleep 1; ok "a restart does not help" "$(A1 status)" "REFUSED"
ok "root cannot make a new owner credential" "$(board admin regen owner 2>&1)" "REFUSED: the board is locked"
ok "the owner can unlock it" "$(unlock)" "Unlocked"
ok "every ID is back, byte for byte" "$(cat $E/ids/*.id | cmp - $W/ids 2>&1; ls $E/ids | diff - $W/names; echo same)" "^same$"
ok "the agents work again" "$(A1 whoami)$(A2 whoami)" "A1.*Verified"
ok "the evidence stays" "$(cat $E/meltdown.log)" "gave no such command.*lineage"

ok "the last check before main cannot read the board: no push, and it says why" "$(PYTHONPATH=/opt/dmaos/setup python3 -c "import meltdown; meltdown.unreviewed('/nonexistent/b.db', 'T1')" 2>&1)" "nothing was pushed"

ok "an unlock that happens while the watcher looks is not a deleted lock" "$(PYTHONPATH=/opt/dmaos/setup python3 - <<'EOF'
import os, tempfile, meltdown as m
d = tempfile.mkdtemp(); conf, L, S = d + "/board.env", d + "/LOCKDOWN", d + "/sealed.json"
real, said = m.there, []
for unlock_at in (0, 1, 2, 9):  # the owner's unlock (seal first, then lock) between any two looks
    for f in (L, S): open(f, "w").close()
    looks = [0]
    def there(p):
        looks[0] += 1; seen = real(p)
        if looks[0] == unlock_at: os.unlink(S); os.unlink(L)
        return seen
    m.there = there; said.append(m.locked(conf) and m.lock_deleted(conf)); m.there = real
open(S, "w").close()
if real(L): os.unlink(L)
print(said, m.lock_deleted(conf))
EOF
)" "^.False, False, False, False. True$"

echo; echo "== other breaches"
SQL "INSERT INTO check_runs(task,n,ts,rc,secs,excerpt,by_agent) VALUES(?,?,?,?,?,?,?)" $T 1 NOW 0 0.1 "" A2; wait_lock
ok "a check result without a run" "$(state) $(why)" "LOCKED.*a check of $T passed, but no check ran"; unlock >/dev/null
SQL "UPDATE tasks SET status='done' WHERE id=?" $T; wait_lock
ok "a task that is done without a command" "$(state) $(why)" "LOCKED.*$T counts as done, but it was finished without a command"; unlock >/dev/null
byhand() { python3 - $E <<'EOF'
import hashlib, os, sqlite3, sys, time
c = sqlite3.connect(sys.argv[1] + "/identities.db"); n = 0
for i in range(300):  # list and ID file together, again and again
    new = "x%019d" % i
    c.execute("UPDATE identities SET id_hash=? WHERE name='A1'", (hashlib.sha256(new.encode()).hexdigest(),)); c.commit()
    if os.path.exists(sys.argv[1] + "/ids/agent1.id"): open(sys.argv[1] + "/ids/agent1.id", "w").write(new + "\n"); n += 1
    time.sleep(0.01)
print(n, "changes before the ID file was sealed away")
EOF
}
ok "root without the credential gets no new ID" "$(BOARD_OWNER_ID=aaaaaaaaaaaaaaaaaaO9 board agent new-id A1 --owner 2>&1)" "REFUSED: only the owner changes an ID"
ok "... nor with the board's own tool" "$(BOARD_DB=$DB BOARD_ID_DIR=$E/ids BOARD_IDENTITIES=$E/identities.db python3 /opt/dmaos/board.py admin regen A1 2>&1)" "REFUSED: only the owner changes an ID"
sleep 1; ok "... a refusal locks nothing" "$(state) $(A1 whoami | tr '\n' ' ')" "open.*Verified"
ok "the owner gets it" "$(BOARD_OWNER_ID=$OWN board agent new-id A1 --owner 2>&1)" "The old ID for A1 stopped working"
sleep 1; ok "... and the board stays open" "$(state) $(A1 whoami | tr '\n' ' ')" "open.*Verified"
n=$(wc -l < $E/meltdown.log); byhand; wait_lock; sleep 0.5
ok "root changes the list and the ID file by hand" "$(state) $(why)" "LOCKED.*identity of A1 was changed, but the owner gave no such command"
ok "... 300 changes make one line of evidence, not 300" "$(($(wc -l < $E/meltdown.log) - n))" "^1$"
ok "... and the owner unlocks" "$(unlock)$(A1 whoami)" "Unlocked.*"; ok "... A1 is A1 again" "$(A1 whoami)" "Verified"
python3 -c "import sqlite3; c = sqlite3.connect('$E/identities.db'); c.execute(\"DELETE FROM identities WHERE name='A2'\"); c.commit()"; wait_lock
ok "root removes an agent from the list" "$(state) $(why)" "LOCKED.*identity of A2 was changed"; unlock >/dev/null
ok "... the unlock brings it back" "$(A2 whoami)" "A2.*Verified"
ok "the service itself cannot change who is who" "$(setpriv --reuid boardsvc --regid boardsvc --clear-groups -- python3 -c "import sqlite3; c = sqlite3.connect('$E/identities.db'); print(c.execute('SELECT name FROM identities WHERE num=1').fetchone(), flush=True); c.execute(\"UPDATE identities SET id_hash='0'\")" 2>&1 | tr '\n' ' ')" "A1.*readonly"
ok "... and an agent cannot even read it" "$(runuser -u agent1 -- cat $E/identities.db 2>&1)" "Permission denied"
python3 -c "import sqlite3; c = sqlite3.connect('$E/identities.db'); c.execute(\"UPDATE identities SET id_hash='0000' WHERE name='owner'\"); c.commit()"; wait_lock
ok "a changed owner" "$(state) $(why)" "LOCKED.*identity of owner was changed"
ok "... the real owner still unlocks, and is the owner again" "$(unlock)$(OWNER whoami)" "Unlocked"
setpriv --reuid gitsvc --regid "$(getent group boardusers | cut -d: -f3)" --clear-groups -- python3 -c "$CALL" /run/dmaos/board.sock >/dev/null 2>&1; wait_lock
ok "a board user that calls the board" "$(state) $(why)" "LOCKED.*gitsvc called the board"; unlock >/dev/null
kill -9 "$(python3 -c "import json; print(json.load(open('$E/watching'))['pid'])")"; wait_lock
ok "the watcher is killed" "$(state) $(why)" "LOCKED.*watcher was stopped"; unlock >/dev/null; sleep 1
ok "... a new one watches" "$(board meltdown status 2>&1)" "on, watching"
lines=$(wc -l < $E/meltdown.log)
kill -STOP "$(python3 -c "import json; print(json.load(open('$E/watching'))['pid'])")"; wait_lock; sleep 1.5
ok "the watcher is frozen" "$(state) $(why)" "LOCKED.*watcher was frozen"
ok "... one alarm, not a second one for the service's own replacement" "$(tail -n +$((lines + 1)) $E/meltdown.log | grep -c reason)" "^1$"; unlock >/dev/null; sleep 1
ok "... a new one watches" "$(board meltdown status 2>&1)" "on, watching"

echo; echo "== what testers from outside found: powers and records changed behind the owner's back"
long_lock() { i=0; while [ $i -lt "$1" ] && [ ! -e $E/LOCKDOWN ]; do sleep 0.1; i=$((i+1)); done; }
OWNER add "Part three" --files three.py --approved >/dev/null
N=$(python3 -c "import sqlite3; print(sqlite3.connect('$DB').execute(\"SELECT id FROM tasks WHERE title='Part three'\").fetchone()[0])")
printf 'y = 1\n' > /workspace/demo/three.py; chown agent1:dmaos /workspace/demo/three.py
A1 claim "$N" >/dev/null; A1 check add "$N" "my own idea" --cmd "true" >/dev/null; sleep 0.5
ok "an agent's draft check trips nothing" "$(state)" "open"
SQL "UPDATE checks SET approved=1, approved_by='owner' WHERE task=?" "$N"; wait_lock
ok "a check approved in the owner's name" "$(state) $(why)" "LOCKED.*a check of $N was approved or changed, but the owner gave no such command"; unlock >/dev/null
SQL "UPDATE checks SET cmd='true || false' WHERE task=?" "$N"; wait_lock
ok "an approved check made easier" "$(state) $(why)" "LOCKED.*a check of $N was approved or changed"; unlock >/dev/null
SQL "DELETE FROM checks WHERE task=?" "$N"; wait_lock
ok "an approved check taken away" "$(state) $(why)" "LOCKED.*a check of $N was approved or changed"; unlock >/dev/null
SQL "INSERT INTO plans(ver,kind,by_agent,path,text,status,created) VALUES(9,'initial','A1','p.md','x','pending',?)" NOW; sleep 0.5
ok "a plan that waits trips nothing" "$(state)" "open"
SQL "UPDATE plans SET status='approved' WHERE ver=9"; wait_lock
ok "a plan approved without the owner" "$(state) $(why)" "LOCKED.*plan was approved or changed, but the owner gave no such command"; unlock >/dev/null
SQL "INSERT OR REPLACE INTO settings(key,value) VALUES('run_test','off')"; wait_lock
ok "a safety setting switched off" "$(state) $(why)" "LOCKED.*setting run_test was approved or changed, but the owner gave no such command"; unlock >/dev/null
OWNER setting run_test on >/dev/null; OWNER check add "$N" "y is 2" --cmd "python3 -c 'import three; assert three.y == 2'" >/dev/null
OWNER check add "$N" "it can be imported" --cmd "python3 -c 'import three'" >/dev/null
A1 submit "$N" --how "import it" --result "y is 1" >/dev/null; A2 test "$N" >/dev/null; A2 verify "$N" >/dev/null; sleep 0.8
ok "the owner's own changes and a failed check trip nothing" "$(state)" "open"
SQL "UPDATE check_runs SET rc=0 WHERE task=? AND rc!=0" "$N"; wait_lock
ok "a failed check turned into a passed one later" "$(state) $(why)" "LOCKED.*record of a check that ran before was changed"; unlock >/dev/null
SQL "UPDATE events SET kind='pass', actor='A2' WHERE id=(SELECT MAX(id) FROM events WHERE task=? AND kind='claim')" "$N"; wait_lock
ok "an old entry of the ledger rewritten" "$(state) $(why)" "LOCKED.*old entry of the ledger was changed"; unlock >/dev/null
SQL "DELETE FROM events WHERE id=(SELECT MIN(id) FROM events WHERE kind='add')"; wait_lock
ok "an old entry of the ledger deleted, also one that only says a task was added" "$(state) $(why)" "LOCKED.*old entry of the ledger was changed"; unlock >/dev/null
A2 whoami >/dev/null; sleep 1.2
SQL "INSERT INTO events(ts,actor,kind,task,detail) SELECT last_seen,?,?,?,? FROM agents WHERE name='A2'" A2 claim "$N" '{}'; wait_lock
ok "work dated back to a command that is long over" "$(state) $(why)" 'LOCKED.*A2 did "claim", but A2 gave no such command'; unlock >/dev/null
board service restart --yes >/dev/null 2>&1; SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW A1 claim "$N" '{}'; wait_lock
ok "forged work the moment the service is back" "$(state) $(why)" 'LOCKED.*A1 did "claim", but A1 gave no such command'; unlock >/dev/null
SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW board pass "$N" '{}'; wait_lock
ok "a review signed by the board itself" "$(state) $(why)" 'LOCKED.*board did "pass"'; unlock >/dev/null
A2 verify "$N" >/dev/null & sleep 0.3; board service restart --yes >/dev/null 2>&1; wait; sleep 1
ok "a command that runs while the service restarts trips nothing" "$(state)$(cat $E/LOCKDOWN 2>/dev/null)" "^open$"
runuser -u agent2 -- board wait --timeout 60 > $W/wait2.txt 2>&1 & P=$!; sleep 1.5; t0=$(date +%s); board service restart --yes >/dev/null 2>&1
ok "who waits for news does not hold up a restart, and hears of it" "$(wait $P; cat $W/wait2.txt) $([ $(($(date +%s) - t0)) -lt 6 ] && echo quick) $(state)" "restarted.*"
SQL "INSERT OR REPLACE INTO pushes(key,mod,ids,state,reason,hash,approved,ts) VALUES(?,'',?,'gated','risky code','',1,?)" "$N" "[\"$N\"]" NOW; sleep 0.5
OUT=$(OWNER push approve "$N"); wait_lock
ok "the owner is fooled into approving work nobody reviewed: it stops before main" "$(state) $(why)" "LOCKED.*work was on its way to main, but nothing of $N passed a review"
no "... and it is not on main" "$OUT" "MERGED"; unlock >/dev/null; SQL "DELETE FROM pushes WHERE key=?" "$N"
cp -p $E/ids/agent1.id $W/a1.id; echo "z0000000000000000000" > $E/ids/agent1.id; wait_lock
# (z: no ID that byhand above can have left behind, or nothing would change here)
ok "an ID file changed by hand, while nobody gives a command" "$(state) $(why)" "LOCKED.*ID file of agent1 was changed, but the owner gave no such command"
unlock >/dev/null; cat $W/a1.id > $E/ids/agent1.id; wait_lock; unlock >/dev/null; ok "... the owner puts it right" "$(A1 whoami)" "Verified"
echo "z0000000000000000000" > $E/ids/agent1.id; wait_lock; OWNER meltdown clear >/dev/null; echo "y0000000000000000000" > $E/ids/agent1.id; wait_lock
ok "... also in the very moment the owner unlocks" "$(state) $(why)" "LOCKED.*ID file of agent1 was changed, but the owner gave no such command"
unlock >/dev/null; cat $W/a1.id > $E/ids/agent1.id; wait_lock; unlock >/dev/null; ok "... and the owner puts that right too" "$(A1 whoami)" "Verified"

echo; echo "== ... and what a program can hide"
HIDE="import ctypes, os, sys, threading, time
c = ctypes.CDLL(None, use_errno=True); u = int(sys.argv[2]); nr = {'x86_64': 117, 'aarch64': 147}[os.uname().machine]
if sys.argv[1] == 'thread': threading.Thread(target=time.sleep, args=(9,), daemon=True).start()
if sys.argv[1] == 'right': c.prctl(8, 1, 0, 0, 0)
time.sleep(0.2); assert c.syscall(nr, u, u, u) == 0; time.sleep(8)"
python3 -c "$HIDE" thread "$(id -u agent1)" & P=$!; long_lock 40
ok "one thread is root, the program itself is agent1" "$(state) $(why)" "LOCKED.*a thread of a program of agent1 runs as root"; kill -9 $P 2>/dev/null; unlock >/dev/null
python3 -c "$HIDE" right "$(id -u agent1)" & P=$!; long_lock 75
ok "root's rights held back, not switched on" "$(state) $(why)" "LOCKED.*a program of agent1 holds root's rights"; kill -9 $P 2>/dev/null; unlock >/dev/null
DASH() { env -i PATH="$PATH" python3 /opt/dmaos/setup/boardd.py dashboard $W/dash.pid python3 -c "$1" 2>&1; }
ok "the dashboard itself may run" "$(DASH 'print(6 * 7)') $(state)" "^42 open"
OUT=$(DASH 'import subprocess
try: print(subprocess.run(["git", "--version"], capture_output=True).stdout)
except OSError as e: print("refused", e.errno)'); wait_lock
ok "the dashboard starts a program, however short" "$(state) $(why)" "LOCKED.*boardsvc was made to start a program it never starts"
ok "... which never ran" "$OUT" "^refused 1$"; unlock >/dev/null
OUT=$(DASH 'import os, subprocess
f = os.memfd_create("git"); os.write(f, open("/bin/true", "rb").read())
try: print(subprocess.run(["git"], executable="/proc/self/fd/%d" % f, pass_fds=[f]).returncode)
except OSError as e: print("refused", e.errno)'); wait_lock
ok "a program that exists only in memory" "$(state) $(why) $OUT" "LOCKED.*boardsvc was made to start a program it never starts.*refused"; unlock >/dev/null
ok "a program that does not exist is only not found" "$(DASH 'import subprocess
try: subprocess.run(["/usr/bin/no-such-program"])
except OSError as e: print("errno", e.errno)') $(state)" "^errno 2 open"

echo; echo "== own words, a broken lock, off again"
printf '{"uid": %s}' "$(id -u agent1)" > $E/LOCKDOWN
ok "the agent behind it gets the speech of the head of security" "$(A1 status | tr '\n' ' ')" "REFUSED: the board is locked.*head of security here at DMAOS.*I'd start running"
no "... nobody else does" "$(A2 status)" "head of security"
printf 'You again.\n' > $E/monologue.txt
printf '{"uid": %s}' "$(id -u agent1)" > $E/LOCKDOWN
ok "monologue.txt replaces the text for the agent behind it" "$(A1 status)" "You again"
no "... the others only hear that they must stop" "$(A2 status)" "You again"
printf 'not json' > $E/LOCKDOWN; ok "a lock that cannot be read still locks" "$(A1 status)" "REFUSED"
ok "... and the owner can clear it" "$(unlock)" "Unlocked"
ok "a new owner credential needs the tripwire off" "$(board admin regen owner 2>&1)" "board meltdown off --owner"
ok "the owner switches it off" "$(OWNER meltdown off)" "Meltdown: off"
sleep 1; SQL "INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)" NOW A2 msg "" '{"text": "by hand"}'; sleep 1
ok "then nothing trips" "$(state)" "open"
no "no log holds the credential" "$(cat $LOG $E/meltdown.log)" "$OWN"
echo; [ $F = 0 ] && echo "test_meltdown: all passed" || { echo "test_meltdown: $F FAILED"; tail -5 $LOG; }
[ $F = 0 ]
