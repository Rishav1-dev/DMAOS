#!/bin/sh
# The tripwire is on from the first minute, so it must stay quiet while the owner and the agents do everything a real
# board does: pushes over HTTP with a token, owner commands, projects, an update. Installs a board: throwaway container only.
#   docker run --rm --init --network none --entrypoint sh -v "$PWD:/src:ro" IMAGE /src/tests/test_meltdown_quiet.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; FROM="$(cd "$HERE/.." && pwd)"
E=/etc/dmaos; DB=/var/lib/board/board.db; W=/tmp/quiet-test; F=0; G=/usr/lib/git-core/git-http-backend
if [ "$(id -u)" != 0 ] || [ ! -e /.dockerenv ] || [ -e $E/board.env ] || [ ! -x $G ]; then echo "SKIP: needs root in a fresh throwaway container, and git"; exit 0; fi
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | tail -8; F=$((F+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | tail -8; F=$((F+1)); else echo "PASS  $1"; fi; }
quiet() { sleep 0.7; if [ -e $E/LOCKDOWN ]; then echo "FAIL  no alarm: $1"; cat $E/LOCKDOWN; echo; F=$((F+1)); OWNER meltdown clear >/dev/null; sleep 1; else echo "PASS  no alarm: $1"; fi; }
A() { u=$1; shift; runuser -u "$u" -- board "$@" 2>&1; }
OWNER() { BOARD_OWNER_ID=$OWN board "$@" --as owner 2>&1; }

mkdir -p $W/src $W/git /workspace
(cd "$FROM" && tar cf - --exclude=.git --exclude=.rollback --exclude=backups --exclude=launch .) | (cd $W/src && tar xf -)
chown -R root:root $W/src; chmod -R go-w $W/src
echo "== a small GitHub: HTTP, and pushes only with the token"
for r in alpha beta; do
  git init -q --bare -b main $W/git/$r.git; git -C $W/git/$r.git config http.receivepack true
  git init -q -b main $W/seed-$r; (cd $W/seed-$r && echo "$r" > README.md && git add -A && git -c user.name=s -c user.email=s@example.test commit -qm seed && git push -q $W/git/$r.git main)
done
cat > $W/server.py <<'PY'
import base64, http.server, os, subprocess, sys
class H(http.server.BaseHTTPRequestHandler):
    def answer(self):
        got = self.headers.get("Authorization", "")
        if got != "Basic " + base64.b64encode(b"x-access-token:test-token-1").decode():
            self.send_response(401); self.send_header("WWW-Authenticate", 'Basic realm="x"'); self.send_header("Content-Length", "0"); self.end_headers(); return
        if self.headers.get("Transfer-Encoding") == "chunked":
            body = b""
            while True:
                n = int(self.rfile.readline(), 16); part = self.rfile.read(n); self.rfile.readline()
                if not n: break
                body += part
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path, _, query = self.path.partition("?")
        env = dict(os.environ, GIT_PROJECT_ROOT=sys.argv[1], GIT_HTTP_EXPORT_ALL="1", PATH_INFO=path, QUERY_STRING=query, REQUEST_METHOD=self.command,
                   CONTENT_TYPE=self.headers.get("Content-Type", ""), CONTENT_LENGTH=str(len(body)), REMOTE_USER="x", HTTP_CONTENT_ENCODING=self.headers.get("Content-Encoding", ""), GIT_PROTOCOL=self.headers.get("Git-Protocol", ""))
        out = subprocess.run([sys.argv[2]], input=body, env=env, capture_output=True).stdout
        head, _, data = out.partition(b"\r\n\r\n")
        rows = [x.decode().split(": ", 1) for x in head.split(b"\r\n") if b": " in x]
        self.send_response(int(dict(rows).get("Status", "200").split()[0]))
        for k, v in rows:
            if k != "Status": self.send_header(k, v)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    do_GET = do_POST = answer
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", 8099), H).serve_forever()
PY
python3 $W/server.py $W/git $G & SRV=$!; trap 'kill $SRV' EXIT; sleep 0.7
U=http://127.0.0.1:8099
git clone -q $W/git/alpha.git /workspace/demo && git -C /workspace/demo remote set-url origin $U/alpha.git

{ PROJECT=/workspace/demo sh $W/src/setup/setup.sh install --yes; sh $W/src/setup/setup.sh start --yes; } > $W/install.log 2>&1
OWN=$(sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}' $W/install.log)
echo; echo "== a fresh install"
ok "the tripwire is on, nobody switched it on" "$(board meltdown status 2>&1)" "Meltdown: on, watching"
ok "it already knows its owner" "$(stat -c '%U%a' $E/owner.pub)" "^root600$"
quiet "the install"


# what `board git setup --owner` stores (it asks in a terminal and takes https only)
mkdir -p $E/git; printf 'URL=http://127.0.0.1:8099/alpha.git\nNAME=Owner\nEMAIL=owner@example.test\nBRANCH=main\n' > $E/git/settings
(umask 077; echo test-token-1 > $E/git/token); chown gitsvc:gitsvc $E/git/token
rm -rf /var/lib/dmaos/git/repo
runuser -u gitsvc -- env HOME=/nonexistent GIT_ASKPASS=$E/git/askpass.sh DMAOS_GIT_TOKEN=$E/git/token git clone -q http://127.0.0.1:8099/alpha.git /var/lib/dmaos/git/repo
board service restart --owner >/dev/null 2>&1; sleep 1
ok "the board's git is ready" "$(board git status 2>&1)" "alpha.git"
quiet "git set up and a restart"

echo; echo "== work, pushed for real"
OWNER setting phase work >/dev/null; OWNER setting claim_unit task >/dev/null
work() { # file: one task from start to main
  OWNER add "Make $1" --files "$1.py" --approved >/dev/null
  t=$(python3 -c "import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute('SELECT id FROM tasks WHERE title=?', ('Make $1',)).fetchone()[0])" "$2")
  A agent1 claim "$t" >/dev/null; echo "x = 1" > "$3/$1.py"; chown agent1:dmaos "$3/$1.py"
  A agent1 submit "$t" --how "import it" --result "x is 1" >/dev/null; A agent2 test "$t" >/dev/null
  A agent2 pass "$t" --close --example "import $1; print($1.x) => 1"; }
said=$(work one $DB /workspace/demo); sleep 2
ok "the repository has the work" "$(git -C $W/git/alpha.git ls-tree --name-only main) $said" "one.py"
ok "... committed under the owner's name" "$(git -C $W/git/alpha.git log -1 --format=%an main)" "^Owner$"
quiet "claim, submit, test, pass, commit and push"
id_of() { python3 -c "import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute('SELECT id FROM tasks WHERE title=? ORDER BY n DESC', (sys.argv[2],)).fetchone()[0])" "$DB" "$1"; }
packs() { ls "$1"/objects/pack/*.pack 2>/dev/null | wc -l; }
for g in /workspace/demo/.git /var/lib/dmaos/git/repo/.git; do  # every pass leaves a pack; above 50 git tidies up by itself
  u=$(stat -c %U $g/objects); i=0
  while [ "$(packs $g)" -le 52 ]; do i=$((i+1)); runuser -u "$u" -- sh -c "cd $g && echo pack-$i | git -c safe.directory='*' hash-object -w --stdin | git -c safe.directory='*' pack-objects -q objects/pack/pack" >/dev/null; done
done; chgrp -R dmaos /workspace/demo/.git/objects; chmod -R g+rwX /workspace/demo/.git/objects
said=$(work fifty $DB /workspace/demo | tr '\n' ' '); sleep 2
ok "work reaches main while git tidies up after 50 passes" "$(git -C $W/git/alpha.git ls-tree --name-only main | tr '\n' ' ') $said" "fifty.py.*PUSHED"
ok "... it did tidy up" "$([ "$(packs /workspace/demo/.git)" -lt 10 ] && echo tidy) $(packs /workspace/demo/.git)" "^tidy"
ok "... and the shared folder follows" "$(git -c safe.directory='*' -C /workspace/demo rev-parse main)" "^$(git -C $W/git/alpha.git rev-parse main)$"; quiet "git tidies up by itself"
OWNER add "Slow one" --files slow.py --approved >/dev/null; t=$(id_of "Slow one"); OWNER check add "$t" "slow" --cmd "sh -c 'sleep 3'" >/dev/null
A agent1 claim "$t" >/dev/null; echo "x = 1" > /workspace/demo/slow.py; chown agent1:dmaos /workspace/demo/slow.py
A agent1 submit "$t" --how "import it" --result "x is 1" > $W/slow.txt & sleep 1; board service restart --owner >/dev/null 2>&1; wait $!
ok "a submit that runs while the owner restarts the service ends well" "$(cat $W/slow.txt)" "SUBMITTED\|Submitted\|submitted"; quiet "a restart during a submit"
A agent2 test "$t" >/dev/null; A agent2 pass "$t" --close --example "import slow; print(slow.x) => 1" > $W/slow.txt & sleep 0.5; board service restart --owner >/dev/null 2>&1; wait $!
ok "... and a pass" "$(cat $W/slow.txt)" "PUSHED"; quiet "a restart during a pass"
OWNER module add M9 --paths nine >/dev/null; mkdir -p /workspace/demo/nine; chown agent1:dmaos /workspace/demo/nine; chmod 2775 /workspace/demo/nine
for n in a b; do OWNER add "Nine $n" --files "nine/$n.py" --module M9 --approved >/dev/null; echo "x = 1" > "/workspace/demo/nine/$n.py"; chown agent1:dmaos "/workspace/demo/nine/$n.py"; done
a=$(id_of "Nine a"); b=$(id_of "Nine b"); A agent1 claim "$a" >/dev/null; A agent1 submit "$a" --how "read it" --result "x is 1" >/dev/null
A agent1 submit "$b" --how "read it" --result "x is 1" >/dev/null; A agent2 test M9 >/dev/null
ok "one of two fails: the other one waits for it" "$(A agent2 fail M9 --tasks "$b" --reason "x must be 2" | tr '\n' ' ')" "PASSED $a"; no "... and is not on main yet" "$(git -C $W/git/alpha.git ls-tree -r --name-only main)" "nine/a.py"
OWNER check add "$a" "later" --cmd "true" >/dev/null; quiet "the owner adds a check after the review"
echo "x = 2" > /workspace/demo/nine/b.py; A agent1 claim "$b" >/dev/null; A agent1 submit "$b" --how "read it" --result "x is 2" >/dev/null; A agent2 test M9 >/dev/null
A agent2 pass M9 --close --example "import nine.b; print(nine.b.x) => 2" > $W/nine.txt
ok "... and goes to main with it" "$(git -C $W/git/alpha.git ls-tree -r --name-only main | tr '\n' ' ') $(tr '\n' ' ' < $W/nine.txt)" "nine/a.py nine/b.py.*PUSHED"; quiet "a check added after the review"

echo; echo "== ordinary days that locked the board once (found by a tester from outside)"
new() { OWNER add "$1" --files "$2" --approved >/dev/null; mkdir -p "/workspace/demo/$(dirname "$2")"; echo "x = 1" > "/workspace/demo/$2"; chown -R agent1:dmaos "/workspace/demo/${2%%/*}"; t=$(id_of "$1"); }
sends() { A agent1 claim "$t" >/dev/null; A agent1 submit "$t" --how "import it" --result "x is 1" >/dev/null; A agent2 test "$t" >/dev/null; }
now() { python3 -c "import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute('SELECT status FROM tasks WHERE id=?', (sys.argv[2],)).fetchone()[0])" "$DB" "$t"; }
OWNER setting review_example on >/dev/null; new "Late check" late.py; sends
A agent2 pass "$t" --close --example "import time; time.sleep(3); import late; print(late.x) => 1" > $W/late.txt & P=$!; sleep 1.5; OWNER check add "$t" "it is there" --cmd "test -s late.py" >/dev/null; wait $P
ok "the owner adds a check while the pass runs: the pass says so" "$(now) $(tr '\n' ' ' < $W/late.txt)" "^testing.*REFUSED: checks 1 have not passed"; quiet "a check added during a pass"
ok "... the reviewer runs it as told" "$(A agent2 verify "$t")" "all automatic checks passed"
ok "... and the pass counts" "$(A agent2 pass "$t" --close --example "import late; print(late.x) => 1")" "PUSHED"; quiet "verify, then pass"; OWNER setting review_example off >/dev/null
new "Busy" busy.py; OWNER check add "$t" "it is there" --cmd "test -s busy.py" >/dev/null; A agent1 claim "$t" >/dev/null
python3 -c "import sqlite3, time
c = sqlite3.connect('$DB', timeout=9, isolation_level=None)
for _ in range(60): c.execute('BEGIN IMMEDIATE'); time.sleep(0.12); c.execute('COMMIT'); time.sleep(0.01)" & P=$!
for i in 1 2 3; do A agent1 try "$t" >/dev/null; done; wait $P; quiet "short checks while the board is busy"
A agent1 submit "$t" --how "import it" --result "x is 1" >/dev/null; A agent2 test "$t" >/dev/null; A agent2 pass "$t" --close --example "import busy; print(busy.x) => 1" >/dev/null; ok "... and the work goes to main" "$(now)" "^done"
new "Clock" clock.py; OWNER check add "$t" "it is there" --cmd "test -s clock.py" >/dev/null; sends
ok "the clock was set back between the checks and the pass: still a review with its checks" "$(PYTHONPATH=/opt/dmaos/setup python3 - "$DB" "$t" <<'PY'
import sqlite3, sys, meltdown
src = sqlite3.connect(sys.argv[1]); c = sqlite3.connect(":memory:"); src.backup(c); c.row_factory = sqlite3.Row
at = c.execute("SELECT MIN(ts) FROM check_runs WHERE task=? AND n=1", (sys.argv[2],)).fetchone()[0]
c.execute("UPDATE check_runs SET ts=ts+5 WHERE task=?", (sys.argv[2],))
c.execute("INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,'A2','pass',?,'{}')", (at + 1, sys.argv[2])); c.execute("UPDATE tasks SET status='passed' WHERE id=?", (sys.argv[2],))
row = lambda: c.execute("SELECT * FROM tasks WHERE id=?", (sys.argv[2],)).fetchone()
print(meltdown.gap(c, row())); c.execute("UPDATE check_runs SET rc=1 WHERE task=?", (sys.argv[2],)); print(meltdown.gap(c, row()))
PY
)" "None"; A agent2 pass "$t" --close --example "import clock; print(clock.x) => 1" >/dev/null
ok "the clock was set back while a short check ran: it still fits its entry, a later one does not" "$(PYTHONPATH=/opt/dmaos/setup python3 -c "
import meltdown as m
print(m.overlap(100.0, 0.06, 100.01, 0.07) > 0, m.overlap(100.0, 0.06, 100.01, -0.33) > 0, m.overlap(100.0, 0.06, 101.0, 0.06) > -0.02)")" "^True True False$"
ok "a program that ends while it is being looked at is nobody's break-in; a living one is looked at" "$(PYTHONPATH=/opt/dmaos/setup python3 -c "
import builtins, io, os, meltdown as m
real, stat = builtins.open, builtins.open('/proc/self/stat').read()
def fake(state):  # the kernel shows no parent (0) for a program that has just ended, or whose parent is outside
    text = 'Name:\tgit\nState:\t%s\nPPid:\t0\nUid:\t2400\t2400\t2400\t2400\nCapEff:\t0\nCapPrm:\t0\nSeccomp_filters:\t9\n' % state
    m.open = lambda path, *a, **k: io.StringIO(stat if path.endswith('/stat') else text)
    return m.proc(4711) is not None
print(fake('X (dead)'), fake('Z (zombie)'), fake('R (running)'), fake('S (sleeping)'))")" "^False False True True$"
runuser -u agent1 -- sh -c "cd /workspace/demo && git -c safe.directory='*' config filter.strip.clean 'touch /tmp/filter-ran; cat' && git -c safe.directory='*' config filter.strip.process 'touch /tmp/filter-ran' && git -c safe.directory='*' config filter.strip.required true && mkdir -p .git/info && echo '*.ipynb filter=strip' >> .git/info/attributes && echo '{}' > notes.ipynb"
ok "a filter in the project's own git settings (git lfs, nbstripout): the owner still sees what is not pushed" "$(OWNER status)" "notes.ipynb"; quiet "a git filter"
ok "... and it never ran" "$(ls /tmp/filter-ran 2>&1)" "No such file"; runuser -u agent1 -- rm -f /workspace/demo/notes.ipynb
new "Route" "app/[slug]/page.py"; sends; A agent2 pass "$t" --close --example "print(1) => 1" > $W/route.txt
ok "a file name with brackets goes to main" "$(git -C $W/git/alpha.git ls-tree -r --name-only main | tr '\n' ' ') $(tr '\n' ' ' < $W/route.txt)" "app/\[slug\]/page.py.*PUSHED"; quiet "a name with brackets"
runuser -u agent1 -- sh -c "umask 077; echo 'project: x' > /workspace/demo/mine.txt"; ok "a plan file that only its writer can read: a clear word" "$(A agent1 plan submit mine.txt)" "REFUSED: the board may not read the plan file: chmod 644"; rm -f /workspace/demo/mine.txt
ok "the board is not emptied under the tripwire's eyes" "$(board admin reset-board --yes 2>&1)" "REFUSED: the tripwire is watching.*board service stop"; quiet "reset-board, refused"
rm -rf /var/log/dmaos; ok "the service starts without its log folder" "$(board service restart --owner 2>&1)$(sleep 1; board service status 2>&1)" "RUNNING"; quiet "a tidied log folder"

echo; echo "== the owner's tools"
ok "a third agent" "$(board agent add agent3 --owner 2>&1)$(A agent3 whoami)" "A3.*Verified"; quiet "agent add"
for n in c d; do OWNER add "Twin $n" --files "twin$n.py" --approved >/dev/null; echo "x = 1" > "/workspace/demo/twin$n.py"; chown agent1:dmaos "/workspace/demo/twin$n.py"; done
for n in c d; do t=$(id_of "Twin $n"); A agent1 claim "$t" >/dev/null; A agent1 submit "$t" --how "import it" --result "x is 1" >/dev/null; done
A agent2 test "$(id_of "Twin c")" >/dev/null; A agent3 test "$(id_of "Twin d")" >/dev/null
A agent2 pass "$(id_of "Twin c")" --close --example "import twinc; print(twinc.x) => 1" > $W/c.txt & P1=$!; A agent3 pass "$(id_of "Twin d")" --close --example "import twind; print(twind.x) => 1" > $W/d.txt; wait $P1
ok "two reviewers pass at the same moment: both go to main" "$(git -C $W/git/alpha.git ls-tree --name-only main | tr '\n' ' ') $(cat $W/c.txt $W/d.txt | grep -c PUSHED)" "twinc.py twind.py *2$"; quiet "two passes at once"
OWNER add "Gone soon" --files gone.py --approved >/dev/null; t=$(id_of "Gone soon"); OWNER check add "$t" "old" --cmd false >/dev/null; OWNER remove "$t" >/dev/null; OWNER add "Next one" --files next.py --approved >/dev/null
ok "a new task never gets the number, and the checks, of a removed one" "was $t, now $(id_of "Next one"); $(OWNER check list "$(id_of "Next one")")" "No checks for"; OWNER remove "$(id_of "Next one")" >/dev/null
printf 'hello \377\376' > $W/raw; A agent1 post "$(cat $W/raw)" >/dev/null; ok "a message with broken characters harms nothing" "$(A agent1 status)" "^[^c]*"; no_file=$(A agent2 status | grep -c "could not write"); ok "... the pages are still written" "$no_file" "^0$"
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do A agent1 status > "$W/many$i.txt" & done; sleep 6; ok "too many commands at once: a clear word, no traceback" "$(cat $W/many*.txt | grep -c Traceback)" "^0$"; quiet "a bad message, a removed task, too many commands"
ok "a new ID for A1" "$(BOARD_OWNER_ID=$OWN board agent new-id A1 --owner 2>&1)$(A agent1 whoami)" "A1.*Verified"; quiet "agent new-id"
ok "... only with the owner credential" "$(BOARD_OWNER_ID=wrong board agent new-id A1 --owner 2>&1)$(A agent1 whoami)" "REFUSED: only the owner.*\|A1.*Verified"; quiet "a refused new-id"
board agent list >/dev/null 2>&1; board agent failures >/dev/null 2>&1; OWNER status >/dev/null; board status >/dev/null 2>&1; OWNER plan show >/dev/null; OWNER push list >/dev/null
OWNER setting cross_module on >/dev/null; OWNER plan request "a search page" >/dev/null; OWNER module list >/dev/null; quiet "lists, settings, a request"
echo test-token-1 > $W/token
ok "a second project" "$(DMAOS_TOKEN_FILE=$W/token board project add beta --url http://127.0.0.1:8099/beta.git --owner 2>&1)" "ADDED beta"; quiet "project add"
ok "switch to it" "$(board project switch beta --owner 2>&1)$(A agent1 status)" "beta"; sleep 1; quiet "project switch"
set -- $(python3 $W/src/setup/projects.py --conf $E/board.env env | sed -n 's/^\(BOARD_DB\|PROJECT\)=//p' | tr -d "'\"")
OWNER setting phase work >/dev/null; OWNER setting claim_unit task >/dev/null
case "$1" in *.db) bdb=$1; bp=$2 ;; *) bdb=$2; bp=$1 ;; esac
said=$(work two "$bdb" "$bp"); sleep 2
ok "work in the second project reaches its own repository" "$(git -C $W/git/beta.git ls-tree --name-only main) $said" "two.py"; quiet "work in the second project"
old=$(md5sum < $E/ids/agent1.id); BOARD_OWNER_ID=$OWN board agent new-id A1 --owner >/dev/null 2>&1
board project switch demo --owner >/dev/null 2>&1; sleep 1; quiet "and back"
ok "an ID changed in one project is changed in the other too" "$(A agent1 whoami)" "A1.*Verified"
sleep 6; A agent2 post "hello" >/dev/null; quiet "an ID changed in the other project"
OWNER meltdown off >/dev/null; OWN=$(board agent new-id owner --owner 2>&1 | sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}'); OWNER meltdown on >/dev/null
board project switch beta --owner >/dev/null 2>&1; sleep 1
ok "a new owner credential is the owner in the other project too" "$(OWNER whoami)" "Verified"; quiet "a new owner credential and a switch"
board project switch demo --owner >/dev/null 2>&1; sleep 1
board project switch beta --owner >/dev/null 2>&1; sleep 1; was=$(grep -v "^AGENTS=" $E/board.env | md5sum)
board agent add agent4 --owner >/dev/null 2>&1; ok "agent add changes only the list of agents" "$(grep -v "^AGENTS=" $E/board.env | md5sum) $(grep "^AGENTS=" $E/board.env)" "^$was AGENTS=agent1 agent2 agent3 agent4$"
board project switch demo --owner >/dev/null 2>&1; sleep 1
ok "an agent added in one project works in the other" "$(A agent4 whoami)" "A4.*Verified"; quiet "agent add and a switch"
board service stop --owner >/dev/null 2>&1   # an install from before the shared list: every board had its own copy
python3 - $E/identities.db "$DB" <<'EOF'
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[2]); con.execute("ATTACH ? AS ids", (sys.argv[1],))
for t in ("identities", "issued"): con.execute("DROP TABLE IF EXISTS main.%s" % t); con.execute("CREATE TABLE main.%s AS SELECT * FROM ids.%s" % (t, t))
con.commit(); con.close(); os.unlink(sys.argv[1])
EOF
ok "(the list of the newer install is really gone)" "$(ls $E/identities.db 2>&1)" "No such file"
chown -R boardsvc:boardsvc /var/lib/board; board service start --owner >/dev/null 2>&1; sleep 1
ok "an older install moves over at the start of the service" "$({ A agent1 whoami; A agent4 whoami; OWNER whoami; } | grep -c Verified) $(ls $E/identities.db)" "^3 $E/identities.db"; quiet "the move to one list"
echo '# changed' >> $W/src/board_help.py
ok "an update from the folder it was installed from" "$(board update --owner 2>&1)$(tail -1 /opt/dmaos/board_help.py)" "# changed"; sleep 1.5; quiet "an update"
ok "the walls hold" "$(board check-walls 2>&1 | tail -3)" "0 failed"; quiet "check-walls"
ok "it still watches" "$(board meltdown status 2>&1)" "on, watching"

echo; echo "== and it is not asleep"
printf 'MELTDOWN=off\n' >> $E/board.env; i=0; while [ $i -lt 50 ] && [ ! -e $E/LOCKDOWN ]; do sleep 0.1; i=$((i+1)); done
ok "root switches it off by hand: the board locks" "$(cat $E/LOCKDOWN 2>&1)" "switched off or its key changed by hand"
i=0; while [ $i -lt 50 ] && ls $E/git $E/projects/*/git 2>&1 | grep -q '^token$'; do sleep 0.1; i=$((i+1)); done  # first the lock, then the seal
ok "... the GitHub token is sealed too" "$(ls $E/git $E/projects/*/git 2>&1 | grep -c '^token$')" "^0$"
ok "the owner unlocks it" "$(OWNER meltdown clear)" "Unlocked"
ok "... the token is back" "$(cat $E/projects/demo/git/token $E/git/token 2>/dev/null)" "test-token-1"
rm -f $E/owner.pub; i=0; while [ $i -lt 50 ] && [ ! -e $E/LOCKDOWN ]; do sleep 0.1; i=$((i+1)); done
ok "root deletes the owner's key: the board locks" "$(cat $E/LOCKDOWN 2>&1)" "its key changed by hand"
ok "the owner unlocks that too" "$(OWNER meltdown clear)" "Unlocked"
ok "the owner may switch it off" "$(OWNER meltdown off)" "Meltdown: off"; sleep 2
ok "... and it stays off, without a lock" "$(board meltdown status 2>&1)" "Meltdown: off. The board is not locked"

echo; echo "== a lost owner credential, as BOARD_SYSTEM.md says"
OWNER meltdown on >/dev/null
ok "root cannot simply make a new one" "$(board admin regen owner 2>&1)" "REFUSED: the tripwire is on"
board service stop --owner >/dev/null 2>&1; sed -i 's/^MELTDOWN=.*/MELTDOWN=off/' $E/board.env; rm -f $E/owner.pub; board service start --owner >/dev/null 2>&1; sleep 1
NEW=$(board admin regen owner 2>&1 | sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}')
ok "the old credential is refused" "$(OWNER whoami)" "REFUSED"
OWN=$NEW; ok "the new one works" "$(OWNER whoami)" "Verified"
ok "... and switches the tripwire on again" "$(OWNER meltdown on)" "on, watching"; quiet "a new credential"
echo; [ $F = 0 ] && echo "test_meltdown_quiet: all passed" || { echo "test_meltdown_quiet: $F FAILED"; tail -12 /var/log/dmaos/boardd.log; }
[ $F = 0 ]
