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

echo; echo "== own words, a broken lock, off again"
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
