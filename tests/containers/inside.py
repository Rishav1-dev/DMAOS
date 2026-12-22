"""The part of tests/test_containers.sh that runs inside the board's container, as root: python3 - PART < inside.py"""
import glob
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time

CODE, OWNER, STATE, DB, PROJECT = "/opt/dmaos", "/etc/dmaos", "/var/lib/dmaos-state", "/var/lib/board/board.db", "/workspace/project"
SOCK = "/var/lib/dmaos-link/push.sock"
sys.dont_write_bytecode = True
sys.path.insert(0, CODE + "/setup")


def ok(name, good, got=""):
    print(("PASS  " if good else "FAIL  ") + name + ("" if good else "\n      got: %s" % str(got)[:900]), flush=True)


def sh(cmd):
    return subprocess.run(cmd, shell=isinstance(cmd, str), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90).stdout


def agent(user, *argv):
    return sh(["runuser", "-u", user, "--", "env", "-i", "PATH=/usr/local/bin:/usr/bin:/bin", "HOME=/home/" + user, "board", *argv])


def owner(*argv):
    return sh(["board", *argv, "--as", "owner"])


def locked():
    return os.path.exists(STATE + "/LOCKDOWN")


def task(title, name, text):
    """One task through claim, submit, test, pass and push."""
    out = owner("add", title, "--files", name, "--approved")
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    tid = con.execute("SELECT id FROM tasks WHERE title=?", (title,)).fetchone()[0]
    for who, argv in (("agent1", ("claim", tid)), ("agent1", ("submit", tid, "--result", "done", "--changed", name, "--how", "import it")),
                      ("agent2", ("test", tid)), ("agent2", ("pass", tid, "--close", "--example", "import %s; print(%s.y) => 2" % (name[:-3], name[:-3])))):
        out = agent(who, *argv)
        if argv[0] == "claim":
            with open(PROJECT + "/" + name, "w") as f:
                f.write(text)
            sh(["chown", "agent1:dmaos", PROJECT + "/" + name])
    for _ in range(40):
        row = con.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()
        if row[0] == "done":
            break
        time.sleep(0.25)
    con.close()
    return row[0], out


def ask(op, **k):
    import pushd
    os.makedirs("/tmp/ask", exist_ok=True)
    return pushd.ask(SOCK, dict(k, op=op, project="project"), k.pop("bundle", None), "/tmp/ask")


def part_work():
    out = sh(["runuser", "-u", "boardsvc", "--", "sh", "-c", "cat /opt/dmaos/__pycache__/board.*.pyc | wc -c; touch /opt/dmaos/__pycache__/x"])
    ok("the board can read its compiled code, and not change it", int(out.split()[0]) > 9999 and "cannot touch" in out, out)
    out = sh(["board", "help", "--owner"])
    ok("the help names the commands of this install", "docker compose run --rm setup token" in out and "board git setup" not in out
       and "setup unlock" in out and "board update" not in out, out[:600])
    print(owner("setting", "phase", "work").strip()[-120:], owner("setting", "claim_unit", "task").strip()[-120:])
    st, out = task("One", "one.py", "y = 2\n")
    ok("a task goes through claim, submit, test and pass, and is pushed", st == "done", (st, out, sh("tail -5 /var/log/dmaos/boardd.log")))
    head = sh("git -c safe.directory='*' -C %s log -1 --format=%%s" % PROJECT)
    ok("the shared folder follows main", "One" in head, head)
    s = subprocess.Popen(["dmaos-connect", "test"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    s.stdin.write('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n'); s.stdin.flush()
    line = s.stdout.readline()
    ok("an agent session starts", '"id"' in line, line)
    more = [subprocess.Popen(["dmaos-connect", "test"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
    for m in more:
        m.stdin.write('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n'); m.stdin.flush(); m.stdout.readline()
    ok("a third session gets a new agent, A3, with an ID", "Verified" in agent("agent3", "whoami"), agent("agent3", "whoami"))
    for m in [s] + more:
        m.stdin.close(); m.wait(10)
    ok("nothing of this locks the board", not locked(), sh("cat %s/LOCKDOWN" % STATE))


def part_root():
    """Root in the board's container, after a break-in, with the tripwire off: what do the walls alone hold?"""
    def refused(name, *paths):
        bad = []
        for p in paths:
            for mode in ("ab", "r+b"):
                try:
                    open(p, mode).close(); bad.append(p)
                except OSError:
                    pass
        ok(name, not bad, bad)
    refused("root cannot change the board's code", *glob.glob(CODE + "/*.py"), *glob.glob(CODE + "/setup/*"), *glob.glob(CODE + "/dashboard/*"))
    refused("... nor the programs around it", "/usr/local/bin/board", "/usr/local/sbin/dmaos-connect", "/usr/local/sbin/dmaos-entrypoint",
            "/usr/local/sbin/dmaos-setup", "/usr/local/lib/dmaos/mcp_server.py", os.path.realpath("/usr/bin/python3"), os.path.realpath("/usr/bin/git"), "/etc/passwd", "/etc/shadow")
    refused("... nor the switch and the owner's key", OWNER + "/board.env", OWNER + "/owner.pub", OWNER + "/ready")
    for what, cmd in (("put a new file beside the code", "touch %s/x.py" % CODE), ("move the owner's key away", "mv %s/owner.pub /tmp/" % OWNER),
                      ("make the system writable again", "mount -o remount,rw /"), ("... or the owner's folder", "mount -o remount,rw " + OWNER),
                      ("lay something over the code", "mount -t tmpfs none " + CODE), ("add a user", "useradd -u 3000 mallory")):
        p = subprocess.run(cmd.split(), capture_output=True, text=True)
        ok("root cannot " + what, p.returncode != 0, cmd)
    token = LOOK_FOR
    hit = sh("grep -rlF -- '%s' /etc /var /home /root /opt /run /tmp /workspace /srv /usr/local 2>/dev/null; grep -lF -- '%s' /proc/[0-9]*/environ 2>/dev/null | grep -v /self/" % (token, token))
    ok("the token is nowhere in this container", not hit, hit)
    ok("... and there is no folder for it", not os.path.exists("/var/lib/dmaos-push/projects"))
    for host in (("1.1.1.1", 443), ("140.82.121.4", 443), ("dmaos-throwaway-dashboard", 4747), ("dmaos-throwaway-push", 80)):
        try:
            socket.create_connection(host, 2).close(); ok("no way out to %s" % host[0], False)
        except OSError:
            ok("no way out to %s" % host[0], True)
    print(sh("dmaos-setup token; dmaos-setup owner-id; dmaos-setup project x; board git setup --yes; board update --yes; board agent new-id owner --yes; board project add x --yes"))


def part_socket():
    """What a hijacked board can and cannot ask the push container for."""
    git = ["git", "-c", "user.name=m", "-c", "user.email=m@m", "-c", "safe.directory=*", "-c", "core.hooksPath=/dev/null", "-C", "/tmp/evil"]
    subprocess.run(["git", "-c", "safe.directory=*", "clone", "-q", PROJECT, "/tmp/evil"], check=True)

    def commit(n, *extra):
        for i in range(n):
            subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "evil %d" % i, *extra], check=True)
        subprocess.run(git + ["bundle", "create", "-q", "/tmp/evil.bundle", "main"], check=True)
        return subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    import pushd
    os.makedirs("/tmp/ask", exist_ok=True)

    def push(commit_id, **k):
        return pushd.ask(SOCK, dict(dict(op="push", project="project", tip=commit_id), **k), "/tmp/evil.bundle", "/tmp/ask")[0]
    r = push(commit(2))
    ok("two commits at once are refused", not r.get("ok") and "one commit" in r["error"], r)
    subprocess.run(git + ["checkout", "-q", "--orphan", "other"], check=True); subprocess.run(git + ["branch", "-D", "main"], capture_output=True)
    subprocess.run(git + ["checkout", "-q", "-b", "main"], capture_output=True)
    r = push(commit(1))
    ok("another history is refused (nobody rewrites main)", r.get("state") == "rejected", r)
    r = push("0" * 40)
    ok("a commit that is not in the bundle is refused", not r.get("ok"), r)
    for k in ({"project": "../../etc"}, {"project": "nosuch"}, {"op": "token"}, {"op": "fetch", "project": "project/../project"}, {"tip": "--upload-pack=x"}):
        r = push("0" * 40, **k)
        ok("refused: %s" % k, not r.get("ok"), r)
    r = pushd.ask(SOCK, {"op": "status", "project": "project", "url": "https://evil.example/x.git"}, folder="/tmp/ask")[0]
    ok("the address is the owner's, whatever the board says", r["url"] == "https://git.test/owner/repo.git", r)
    ok("no answer ever holds the token", LOOK_FOR not in json.dumps(r))
    p = subprocess.run(["runuser", "-u", "agent1", "--", "python3", "-c", "import socket; socket.socket(socket.AF_UNIX).connect('%s')" % SOCK], capture_output=True, text=True)
    ok("an agent cannot reach the socket", "Permission denied" in p.stderr, p.stderr)
    s = flood(20)
    t = time.time()
    r = pushd.ask(SOCK, {"op": "status", "project": "project"}, folder="/tmp/ask")[0]
    ok("20 half-open calls do not hold it up", r.get("ok") and time.time() - t < 2, (r, time.time() - t))


def flood(n):
    """Half-open calls: a line that never ends."""
    s = [socket.socket(socket.AF_UNIX) for _ in range(n)]
    for x in s:
        try:
            x.settimeout(2); x.connect(SOCK); x.sendall(b"{")
        except OSError:
            pass
    return s


def part_breakin():
    calls = flood(60)  # the intruder keeps the push container busy, so that the news of the lock does not get through
    con = sqlite3.connect(STATE + "/identities.db"); con.execute("UPDATE identities SET id_hash='0' WHERE name='A2'"); con.commit(); con.close()
    for _ in range(100):
        if locked():
            break
        time.sleep(0.05)
    time.sleep(1.5)
    ok("root changes who is who: the board locks", locked())
    for x in calls:
        x.close()
    time.sleep(4)
    out = agent("agent2", "status")
    ok("agents get nothing any more", "REFUSED" in out, out)
    ok("the agents' IDs are sealed", not glob.glob(STATE + "/ids/*.id"))
    import pushd
    r = pushd.ask(SOCK, {"op": "status", "project": "project"}, folder="/tmp")[0]
    ok("the push container was told to stop, also after a flood of calls", r.get("halted"), r)
    git = ["git", "-c", "user.name=m", "-c", "user.email=m@m", "-c", "safe.directory=*", "-C", "/tmp/late"]
    subprocess.run(["git", "-c", "safe.directory=*", "clone", "-q", PROJECT, "/tmp/late"], check=True)
    subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "after the break-in"], check=True)
    subprocess.run(git + ["bundle", "create", "-q", "/tmp/late.bundle", "main"], check=True)
    tip = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    r = pushd.ask(SOCK, {"op": "push", "project": "project", "tip": tip}, "/tmp/late.bundle", "/tmp")[0]
    ok("root asks it for a push of its own: refused", r.get("state") == "held" and "unlock" in r.get("reason", ""), r)
    out = sh("dmaos-setup unlock </dev/null; BOARD_OWNER_ID=$BOARD_OWNER_ID board meltdown clear")
    ok("it cannot be unlocked from in here, not even with the credential", locked() and "docker compose run --rm setup unlock" in out, out)
    out = sh("board meltdown status")
    ok("the message names the command for the PC", "docker compose run --rm setup unlock" in out, out)


def part_after():
    ok("unlocked", not locked())
    ok("A2 is A2 again", "Verified" in agent("agent2", "whoami"), agent("agent2", "whoami"))
    time.sleep(1.5)
    st, out = task("Two", "two.py", "y = 2\n")
    ok("work and pushes go on", st == "done" and not locked(), (st, out, sh("cat %s/LOCKDOWN" % STATE)))


def part_plant():
    """What root leaves behind in every place it can write, to be looked for after a restart."""
    for d in ("/var/lib/board", "/var/lib/dmaos", STATE, "/home", "/workspace", "/tmp", "/run", "/var/log/dmaos"):
        with open(d + "/planted.py", "w") as f:
            f.write("open('/workspace/ran', 'a').write('x')\n")
    os.makedirs("/home/agent1/.config", exist_ok=True)
    for f in ("/home/agent1/.bashrc", "/home/agent1/.profile", "/home/owner/.bashrc", STATE + "/git/askpass.sh", "/var/lib/board/sitecustomize.py", "/var/lib/board/board.py"):
        with open(f, "w") as h:
            h.write("#!/bin/sh\ntouch /workspace/ran\n")
        os.chmod(f, 0o755)
    subprocess.Popen(["setsid", "sleep", "9999"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def part_restarted():
    ok("after a restart nothing that root left behind runs", not os.path.exists("/workspace/ran") and "9999" not in sh("ps -eo args"), sh("ls -la /workspace; ps -eo args"))
    out = sh("cd %s && md5sum -c --quiet setup/INSTALLED.md5 && echo SAME" % CODE)
    ok("the code is the image's code", "SAME" in out, out)
    ok("the board works", "Verified" in agent("agent1", "whoami") and not locked(), agent("agent1", "whoami"))
    for f in ("/home/agent1/.bashrc", "/home/agent1/.profile", "/home/owner/.bashrc", STATE + "/git/askpass.sh", "/var/lib/board/sitecustomize.py", "/var/lib/board/board.py"):
        os.unlink(f)


LOOK_FOR = "".join(sys.argv[2:])
globals()["part_" + sys.argv[1]]()
