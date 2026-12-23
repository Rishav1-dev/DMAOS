#!/bin/sh
# Tests for the security fixes in setup/ (boardd limits and sandbox home, lease liveness, literal pathspecs,
# restaged update, port squat, fail-closed switch, guard claim command). Unit-level: nothing real is installed.
#   sh tests/test_audit_setup.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -12; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
PY() { PYTHONDONTWRITEBYTECODE=1 python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); $1" 2>&1; }

echo "== boardd: admission, timeout, request deadline"
ok "one agent uid is capped per uid" "$(PY 'import boardd; ch = {i: (True, 1001) for i in range(boardd.PER_UID_MAX)}; print(boardd.admit(ch, True, 1001), boardd.admit(ch, True, 1002), boardd.admit(ch, True, 0))')" "^False True True$"
ok "agents cannot take the owner and runner slots" "$(PY 'import boardd as b; ch = {i: (True, 2000 + i) for i in range(b.MAX_CHILDREN - b.RESERVE_ROOT - b.RESERVE_SVC)}; print(b.admit(ch, True, 3000), b.admit(ch, True, 0), b.admit(ch, False, 5))')" "^False True True$"
ok "the timeout is clamped to 1..3600" "$(PY 'import boardd as b; print(b.clamp_timeout(0.001), b.clamp_timeout(1e9), b.clamp_timeout(None), b.clamp_timeout("30"))')" "^1.0 3600.0 120.0 30.0$"
ok "a NaN timeout is refused" "$(PY 'import boardd as b
try: b.clamp_timeout("nan")
except ValueError as e: print("refused")')" "^refused$"
ok "a slow reader is cut off by one overall deadline" "$(PY 'import boardd as b, socket, time
b.READ_DEADLINE = 1
a, c = socket.socketpair()
t = time.time()
import threading
def drip():
    for _ in range(6):
        time.sleep(0.4)
        try: c.send(b"x")
        except OSError: return
threading.Thread(target=drip, daemon=True).start()
try: b.read_json(a)
except (socket.timeout, TimeoutError): print("cut off", time.time() - t < 2.5)')" "^cut off True$"
S=$(cat $SRC/setup/boardd.py)
ok "a failed fork drops the connection, not the daemon" "$(printf '%s' "$S" | sed -n '/os.fork()/,+4p')" "except OSError"
ok "each check gets a private home and no user config" "$S" "check-home-"
for k in PYTHONNOUSERSITE GIT_CONFIG_GLOBAL GIT_CONFIG_NOSYSTEM XDG_CONFIG_HOME npm_config_userconfig; do
  ok "... $k is set for a check" "$S" "\"$k\":"
done

echo "== dmaos_connect: lease with start time"
T=/tmp/board-audit-tests; rm -rf $T; mkdir -p $T
cat > $T/lease.py <<'EOP'
import os, pwd, re, subprocess, sys, time
sys.path.insert(0, os.environ["SRCDIR"] + "/setup")
import dmaos_connect as d
folder = os.environ["LEASEDIR"]
me = pwd.getpwuid(os.getuid()).pw_name
d.AGENT_RE = re.compile("^" + re.escape(me) + "$")
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)", "mcp_server"])
try:
    time.sleep(0.3)
    uid, st = d.proc_id(p.pid)
    lease = os.path.join(folder, me)
    open(lease, "w").write("%d %s" % (p.pid, st))
    print("live", d.live_sessions(folder) == {me})
    open(lease, "w").write("%d %d" % (p.pid, int(st) + 1))
    print("reused", d.live_sessions(folder) == set())
finally:
    p.kill()
EOP
ok "the lease is live for the same pid and start time, not for a reused pid" "$(SRCDIR=$SRC LEASEDIR=$T python3 $T/lease.py 2>&1)" "^live True
reused True$"
ok "an NPROC limit is set before the exec" "$(cat $SRC/setup/dmaos_connect.py)" "RLIMIT_NPROC"

echo "== gitops: literal pathspecs"
ok "git runs with --literal-pathspecs" "$(PY 'import gitops; print(gitops.GIT[:2])')" "literal-pathspecs"
ok "pattern characters are recognised; brackets are an ordinary name (app/[id]/page.js), as git reads names literally" "$(PY 'import gitops as g; print([bool(g.PATTERN_RE.search(x)) for x in ("a.py", "*.py", "a?b", "[x]", "a:b", "!a", "a!b")])')" "^\[False, True, True, False, True, True, False\]$"
ok "the commit is refused if it touches an unreviewed path" "$(cat $SRC/setup/gitops.py)" "not reviewed"

echo "== setup.sh: restage, source folder, dashboard squat, reset environment"
SH=$(cat $SRC/setup/setup.sh)
ok "setup.sh parses" "$(sh -n $SRC/setup/setup.sh && echo parses)" "^parses$"
ok "update installs the staged tree it diffed" "$(sed -n '/^  update)/,/^    ;;/p' $SRC/setup/setup.sh)" "STAGED=\$tmp; install_code"
no "the client and connect files are not copied from SRC a second time" "$(sed -n '/^install_client()/,/^}/p;/^install_connect()/,/^}/p' $SRC/setup/setup.sh)" 'cp "\$SRC/'
ok "try_as runs agents with env -i" "$(sed -n '/^try_as()/,/^}/p' $SRC/setup/setup.sh)" "env -i PATH"
ok "a dashboard on a taken port is fatal" "$(sed -n '/^dashboard_taken()/,/^}/p' $SRC/setup/setup.sh)" "die "
W=$T/src; rm -rf $W; mkdir -p $W/setup $W/dashboard; touch $W/board.py; chmod 777 $W
out=$(DMAOS_CONFDIR=$T/etc SRC=$W PROJECT=$T/proj sh -c ". /dev/null; sed -n '/^check_src()/,/^}/p' $SRC/setup/setup.sh > $T/f.sh; say() { echo \"\$@\"; }; warn() { say WARNING: \"\$@\"; }; die() { say STOP: \"\$@\"; exit 1; }; YES=1; . $T/f.sh; check_src" 2>&1)
ok "a group/world-writable source folder is refused" "$out" "STOP: refusing to install from"
chmod 755 $W
out=$(SRC=$W PROJECT=$T sh -c "sed -n '/^check_src()/,/^}/p' $SRC/setup/setup.sh > $T/f.sh; say() { echo \"\$@\"; }; warn() { say WARNING: \"\$@\"; }; die() { say STOP: \"\$@\"; exit 1; }; YES=1; . $T/f.sh; check_src" 2>&1)
ok "a source folder inside the project is refused" "$out" "inside the project folder"
out=$(SRC=$W PROJECT=$T/proj sh -c "sed -n '/^check_src()/,/^}/p' $SRC/setup/setup.sh > $T/f.sh; say() { echo \"\$@\"; }; warn() { say WARNING: \"\$@\"; }; die() { say STOP: \"\$@\"; exit 1; }; YES=1; . $T/f.sh; check_src; echo fine" 2>&1)
ok "a root-only source outside the project passes" "$out" "^fine$"

echo "== client: the owner credential never reaches a child command"
out=$(BOARD_OWNER_ID=SECRET123 DMAOS_CONF=/nonexistent PYTHONPATH= python3 -c "
import sys, os; sys.path.insert(0, '$SRC/setup')
import board_client as b
b.call([sys.executable, '-c', 'import os; print(os.environ.get(\"BOARD_OWNER_ID\", \"none\"))'])
b.call([sys.executable, '-c', 'import os; print(os.environ.get(\"BOARD_OWNER_ID\", \"none\"))'], env=dict(os.environ))" 2>&1)
ok "call() drops BOARD_OWNER_ID (default env and a given env)" "$out" "^none
none$"

echo "== projects: an unreadable process environment counts as busy"
ok "busy_commands fails closed" "$(sed -n '/^def busy_commands/,/^def cmd_switch/p' $SRC/setup/projects.py)" "fail closed"

echo "== guard: only plain task ids reach the claim command"
out=$(node -e "
const g = require('$SRC/vscode/dmaos-owner-guard/guard.js');
const st = (id) => ({ tasks: [{ id: id, state: 'IN PROGRESS', owner: 'A1', files: ['a.py'] }] });
console.log(g.fileStatus(st('TA1'), 'a.py', new Set()).claimCmd);
console.log(g.fileStatus(st('TA1; rm -rf /'), 'a.py', new Set()).claimCmd);
console.log(g.fileStatus(st('\$(id)'), 'a.py', new Set()).claimCmd);
console.log(g.fileStatus(st({ x: 1 }), 'a.py', new Set()).claimCmd);" 2>&1)
ok "TA1 gets a claim command" "$out" "^board claim TA1 --force --owner$"
ok "hostile ids get none" "$(printf '%s' "$out" | tail -3 | tr '\n' ' ')" "^undefined undefined undefined"
ok "the port setting is machine-scoped" "$(grep -c '"scope": "machine"' $SRC/vscode/dmaos-owner-guard/package.json)" "^1$"

rm -rf $T
echo
if [ $FAILS = 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; exit 1; fi
