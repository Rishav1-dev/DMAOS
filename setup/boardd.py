#!/usr/bin/env python3
"""boardd - the board service for enforced identity (R6).  MIT License (see LICENSE).

Started by the owner as root (setup.sh start). Standard library only. Two Unix sockets:

  board socket  (root:boardusers 0660; agents and the owner connect through /usr/local/bin/board)
      1. The kernel tells us the caller's uid (SO_PEERCRED). The client cannot lie about it.
      2. For an agent we take that OS user's ID from the root-only store (ID_DIR/<user>.id). The agent never sees,
         holds or types it. For root we take the owner credential the owner typed (if any).
      3. We run board.py as boardsvc, passing BOARD_PEER_USER and BOARD_PRESENTED_ID in its environment (readable
         only by boardsvc and root). The board checks the ID hash AND that it belongs to that OS user.
      4. Output is streamed back in frames; the exit code comes last. If the client goes away the run is stopped.

  runner socket (root:boardsvc 0660; only boardsvc may use it)
      Runs one owner-approved check command as the `sandbox` user, with a clean environment and a timeout, so agent
      code never runs with the board's rights. With a run id (R7) it runs in a fresh copy of that test copy (main +
      the task's own files), otherwise in the project folder. The sandbox user never gets the project group.

  git socket (R7; root:boardsvc 0660; only boardsvc may use it)
      The board's file and git work (setup/gitops.py): test copies, held bytes, commit and push as gitsvc with the
      token only gitsvc can read, and the shared folder's pointer move as gitsync.

The service never prints or logs an ID. Its log holds the OS user, the command name and the exit code.
"""
import grp
import contextlib
import fcntl
import json
import mmap
import os
import pwd
import re
import select
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import shutil
import tempfile
import time

import commands
import execguard
import gitops
import meltdown
import netguard
import projects

CONF = os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env")
MAX_CHILDREN = 32
PER_UID_MAX = 6      # simultaneous board requests one enrolled (non-root) uid may hold
RESERVE_ROOT = 4     # slots only uid 0 (the owner) can use
RESERVE_SVC = 8      # slots only the boardsvc runner/git sockets can use
READ_DEADLINE = 10   # seconds for the WHOLE request line, not per recv
MIN_TIMEOUT, MAX_TIMEOUT = 1.0, 3600.0
MAX_REQUEST = 256 * 1024
MAX_CHECK_OUTPUT = 1024 * 1024
CLIENT_ENV = ("BOARD_VERBOSE",)  # the only client variables passed on
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def load_conf(path=CONF):
    c = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                c[k.strip()] = v.strip().strip('"')
    for k in ("PROJECT", "CODE", "BOARD_DB", "BOARD_OUT", "ID_DIR", "RUN_DIR", "RUNNER_DIR", "LOG"):
        if not c.get(k):
            raise SystemExit("boardd: %s missing in %s" % (k, path))
    for k, v in (("SERVICE_USER", "boardsvc"), ("SANDBOX_USER", "sandbox"), ("PROJECT_GROUP", "dmaos"),
                 ("USERS_GROUP", "boardusers")):
        c.setdefault(k, v)
    return c


C = {}
CHILDREN = {}  # handler pid -> (on the board socket, peer uid)


def log(msg):
    try:
        with open(C["LOG"], "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def peer(conn):
    pid, uid, gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    return pid, uid, gid


def frame(conn, kind, payload):
    conn.sendall(kind + struct.pack(">I", len(payload)) + payload)


def read_json(conn):
    end = time.time() + READ_DEADLINE
    buf = b""
    try:
        while b"\n" not in buf:
            left = end - time.time()
            if left <= 0:
                raise socket.timeout("request not received in time")
            conn.settimeout(left)
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > MAX_REQUEST:
                raise ValueError("request too large")
    finally:
        conn.settimeout(None)
    req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    if not isinstance(req, dict):
        raise ValueError("bad request")
    if isinstance(req.get("argv"), list):  # bytes that are no text arrive as half characters, which no file can hold
        req["argv"] = [x.encode("utf-8", "replace").decode() if isinstance(x, str) else x for x in req["argv"]]
    return req


def read_request(conn):
    req = read_json(conn)
    argv = req.get("argv")
    if not (isinstance(argv, list) and len(argv) <= 200 and all(isinstance(x, str) and len(x) <= 8192 for x in argv)):
        raise ValueError("bad argv")
    return req


def ids_of(name):
    p = pwd.getpwnam(name)
    return p.pw_uid, p.pw_gid


def project_gid():
    return grp.getgrnam(C["PROJECT_GROUP"]).gr_gid


def active_conf():
    """The service config with the ACTIVE project's paths over it. Without a project registry (one project, as
    before), it is the service config itself: the service never creates the registry on its own."""
    try:
        p = projects.load(CONF)
    except OSError:
        return dict(C)
    if not os.path.isfile(p["ACTIVE_FILE"]):
        return dict(p, **C)
    # the active project's paths over the service config WITH its defaults (SANDBOX_USER, SERVICE_USER ...): an
    # an older install does not name them in board.env, and test copies would then stay root's
    out = dict(C)
    out.update(projects.service_env(p))
    for k, v in C.items():
        if not out.get(k):
            out[k] = v
    return out


def git_safe_env(a):
    # Git refuses a repository owned by another user. This marks only the project as safe, for this process only,
    # through git's own environment mechanism; no git config file is changed.
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": a["PROJECT"]}


def git_conf(a=None):
    """The gitops view of the active project (paths and users)."""
    a = a or active_conf()
    g = {k: a.get(k, "") for k in ("PROJECT", "SANDBOX_USER")}
    g.update({"GIT_DIR": a.get("GIT_DIR", "/var/lib/dmaos/git/repo"), "GIT_CONF_DIR": a.get("GIT_CONF_DIR", "/etc/dmaos/git"),
              "RUNS_DIR": a.get("RUNS_DIR", "/var/lib/dmaos/runs"), "HELD_DIR": a.get("HELD_DIR", "/var/lib/dmaos/held"),
              # an older install has no such keys: never default to root
              "GIT_USER": a.get("GIT_USER", "gitsvc"), "SYNC_USER": a.get("SYNC_USER", "gitsync"),
              "BOARD_CONFIG": os.path.join(a["CODE"], "board.config.json")})
    if a.get("STATE_DIR"):  # started from compose.yaml: the audit's containers mount this folder
        g["AUDIT_DIR"] = "/var/lib/dmaos-audit"
    if a.get("PUSH_SOCKET"):  # the token is in a container of its own (pushd.py)
        g.update(PUSH_SOCKET=a["PUSH_SOCKET"], PUSH_NAME=a.get("PROJECT_NAME") or projects.default_name(a))
    return g


def git_ready(a=None):
    return os.path.isfile(os.path.join(git_conf(a)["GIT_CONF_DIR"], "settings"))


def read_id(user):
    path = os.path.join(C["ID_DIR"], "%s.id" % user)
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""



def board_db():
    try:
        return active_conf()["BOARD_DB"]
    except projects.ProjectError:
        return C["BOARD_DB"]


def test_users():
    return [x.strip() for x in C.get("ALLOWED_USERS", "").split(",") if x.strip()]


def lock_text(uid):
    return "REFUSED. " + meltdown.for_owner(CONF) if uid == 0 else meltdown.for_agent(CONF, uid)


def drain(conn):
    """Take in what the caller sent: closing with unread data would lose our answer."""
    try:
        conn.settimeout(2)
        conn.recv(MAX_REQUEST)
    except OSError:
        pass
    finally:
        conn.settimeout(None)


# ------------------------------------------------------------------ the tripwire (setup/meltdown.py, execguard.py)

WHO = None       # meltdown.Who: who may run as whom
PIPE = (-1, -1)  # what the handlers saw, for the watcher
LOOKED = mmap.mmap(-1, 8)  # shared with the watcher: up to when it has looked at everything (0.0: not once yet)
GUARDED = False  # can this kernel hold a program start (execguard.py)?
PROGRAMS = ("/usr/bin/git", "/usr/local/bin/git", "/usr/bin/ctags-universal", "/usr/bin/ctags", "/usr/local/bin/ctags")


def tell(what, **k):
    try:
        meltdown.tell(PIPE[1], what, **k)
    except OSError:
        pass


def trip(why, sock, pid, uid, cmd="", **k):
    meltdown.trip(CONF, board_db(), why, sock, pid, uid, cmd, **k)
    log("MELTDOWN %s (uid %s, pid %s)" % (why, uid, pid))
    if not WHO:  # the dashboard's keeper: the watcher sees the lock and stops the rest
        return
    if not meltdown.locked(CONF):  # the lock could not be written: stop the service instead
        log("MELTDOWN could not lock the board: stopping the service")
        os.kill(os.getppid(), signal.SIGTERM)
    meltdown.halt(WHO.service)


def watch(conn, uid, sock, forged=False):
    """Is the board locked, now or already? A caller that cannot be who it is by the rules is a breach."""
    if meltdown.locked(CONF):
        return True
    if not meltdown.enabled(CONF):
        return False
    pid = peer(conn)[0]
    WHO.refresh()
    chain = meltdown.lineage(pid)
    why = meltdown.breach(chain, WHO) if chain else None
    if forged:
        why = "somebody made an owner credential that the owner did not make"
    elif not why and uid in WHO.staff and sock == "board":
        why = "%s called the board" % WHO.staff[uid]
    elif not why and uid != 0 and sock != "board" and uid != ids_of(C["SERVICE_USER"])[0]:
        why = "%s reached the board's inner %s socket" % (meltdown.user_of(uid), sock)
    if not why:
        return False
    trip(why, "a call to the %s socket" % sock, pid, uid, chain=chain,
         agent=(WHO.behind(chain) or asker(pid) or None) if chain else WHO.agent_of(uid) if WHO.is_agent(uid) else None,
         detail=meltdown.cmdline(pid)[:4])
    if chain and not forged:
        meltdown.kill_tree(pid)
    return True


def git_programs(path, argv):
    """What git itself may start: its own helpers, the script that reads the token, and a local remote's other half."""
    a = active_conf()
    ask = a.get("ASKPASS") or os.path.join(a.get("GIT_CONF_DIR", "/etc/dmaos/git"), "askpass.sh")
    name = os.path.basename(path)
    return (path in PROGRAMS or path.startswith(("/usr/lib/git-core/", "/usr/libexec/git-core/")) or path == os.path.realpath(ask)
            or (name == "cat" and argv[1:] == [os.path.join(os.path.dirname(ask), "token")])
            or (path == os.path.realpath("/bin/sh") and argv[1:2] == ["-c"] and argv[3:] in ([], argv[2:3])
                and re.fullmatch(r"git-(upload|receive)-pack '[^']*'", argv[2]) is not None))


def guard(uid, gid, allowed, agent=None, always=False):
    """Holds every program start of a service user until it is checked. None while the tripwire is off; always: also
    then, for a program that stays when the owner switches it on."""
    if not (GUARDED and (always or meltdown.enabled(CONF))):
        return None

    def bad(pid, path, argv):
        if meltdown.enabled(CONF):
            trip("%s was made to start a program it never starts" % meltdown.user_of(uid), "a program start", pid, uid, path,
                 agent=agent, detail=[x[:300] for x in argv])
    return execguard.Guard(uid, gid, allowed, bad)


def dashboard(pidfile, cmd):
    """The dashboard (board.py serve) needs no other program at all, so one that it starts is a break-in. Started by
    setup.sh. This process stays next to it, as root, to judge; it ends with it."""
    global GUARDED
    C.update(load_conf())
    GUARDED = execguard.supported()
    su, sg = ids_of(C["SERVICE_USER"])
    held = guard(su, sg, lambda path, argv: False, always=True)
    env = dict(os.environ)
    if C.get("STATE_DIR"):  # started from compose.yaml: it has the auditors' examples run (board_audit.checker), by the service like every check
        env.update(BOARD_RUNNER=os.path.join(C["RUNNER_DIR"], "runner.sock"), BOARD_GIT=os.path.join(C["RUNNER_DIR"], "git.sock"))
    p = subprocess.Popen([shutil.which(cmd[0])] + cmd[1:], stdin=subprocess.DEVNULL, user=su, group=sg, close_fds=True, env=env,
                         extra_groups=os.getgrouplist(C["SERVICE_USER"], sg), start_new_session=True,
                         preexec_fn=held.lock if held else None)
    meltdown.write(pidfile, "%d\n" % p.pid, 0o644)
    signal.signal(signal.SIGTERM, lambda *_: p.terminate())
    return p.wait()


def confirmed():
    """What this process has read, the watcher has looked at too, and found nothing. So work that was forged a moment
    ago and sent off at once does not get past it. False: it does not answer, or the board is locked by now."""
    now, end = time.monotonic(), time.monotonic() + 5
    while struct.unpack("d", LOOKED[:8])[0] < now and time.monotonic() < end and not meltdown.locked(CONF):
        time.sleep(0.02)
    return struct.unpack("d", LOOKED[:8])[0] >= now and not meltdown.locked(CONF)


def new_id(name, presented):
    """A new ID for an agent: root's work, but only the owner's decision. The watcher hears of it before it happens."""
    if meltdown.proof(CONF, presented) != "owner":
        return 1, "REFUSED: only the owner changes an ID, being root is not enough: board agent new-id %s --owner\n" % name[:20]
    a, su = active_conf(), C["SERVICE_USER"]
    env = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": "/root", "PYTHONDONTWRITEBYTECODE": "1", "BOARD_DB": a["BOARD_DB"],
           "BOARD_ROOT": a["PROJECT"], "BOARD_OUT": a["BOARD_OUT"], "BOARD_ID_DIR": C["ID_DIR"], "BOARD_OWNER_ID": presented,
           "BOARD_IDENTITIES": meltdown.path(CONF, "identities.db"), "DMAOS_CONFDIR": meltdown.folder(CONF)}
    tell("start", id=os.getpid(), who="owner", uid=0, cmd="admin")
    p = subprocess.run([sys.executable, os.path.join(C["CODE"], "board.py"), "admin", "regen", name], env=env, text=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    tell("end", id=os.getpid())
    subprocess.call(["chown", "-R", "%s:" % su, os.path.dirname(a["BOARD_DB"])], stderr=subprocess.DEVNULL)
    return p.returncode, p.stdout


def handle_board(conn, uid):
    try:
        user = pwd.getpwuid(uid).pw_name
    except KeyError:
        user = ""
    extra = test_users()
    allowed = uid == 0 or (user and (user in grp.getgrnam(C["USERS_GROUP"]).gr_mem or user in extra))
    if not allowed:
        if uid in WHO.staff:
            watch(conn, uid, "board")
        frame(conn, b"O", b"REFUSED: this OS user is not enrolled with the board\n")
        frame(conn, b"X", b"1")
        log("refused uid=%d user=%s (not in boardusers)" % (uid, user or "?"))
        return
    try:
        req = read_request(conn)
    except (ValueError, OSError, socket.timeout) as e:
        frame(conn, b"O", ("REFUSED: %s\n" % e).encode())
        frame(conn, b"X", b"1")
        return
    if uid == 0:
        user = "root"
        presented = req.get("id") if isinstance(req.get("id"), str) else ""
    else:
        presented = read_id(user)  # anything the client sent as an ID is ignored for agents
    who = "root"
    if uid == 0 and presented and meltdown.enabled(CONF):
        who = meltdown.proof(CONF, presented) or "root"
        if who == "owner" and not meltdown.there(meltdown.path(CONF, "owner.pub")):
            meltdown.enroll(CONF, presented)  # a board from before the tripwire: it learns its owner now
    if watch(conn, uid, "board", who == "forged") or req["argv"][:1] == ["meltdown"]:
        if uid == 0 and req["argv"][:1] == ["meltdown"]:
            rc, text = meltdown.command(CONF, board_db(), req["argv"], presented, lambda: tell(
                "owner", on=meltdown.enabled(CONF), pub=meltdown.read_json(meltdown.path(CONF, "owner.pub"))))
        elif meltdown.locked(CONF):
            rc, text = 1, lock_text(uid)
        else:
            rc, text = 1, "REFUSED: only the owner can use board meltdown\n"
        frame(conn, b"O", text.encode())
        frame(conn, b"X", str(rc).encode())
        log("board user=%s cmd=%s rc=%d%s" % (user, (req["argv"] or ["-"])[0][:20], rc,
                                              " (locked)" if meltdown.locked(CONF) else ""))
        return
    if uid == 0 and req["argv"][:2] == ["admin", "regen"] and len(req["argv"]) > 2:
        rc, text = new_id(req["argv"][2], presented)
        frame(conn, b"O", text.encode())
        frame(conn, b"X", str(rc).encode())
        log("board user=root cmd=admin regen %s rc=%d" % (ascii(req["argv"][2][:20]), rc))
        return
    while board_command(conn, uid, user, who, presented, req):
        pass  # the owner switched projects while it waited for work: it goes on waiting, in the new one


def board_command(conn, uid, user, who, presented, req):
    """Runs one command of the board. True: it was a wait that made room for a project switch."""
    no = commands.refusal(req["argv"]) if uid != 0 else None
    if no:  # not in the dictionary: nothing starts
        frame(conn, b"O", no.encode())
        frame(conn, b"X", b"1" if no.startswith("REFUSED") else b"2")
        log("board user=%s refused, not in the dictionary: %s" % (user, ascii(" ".join(req["argv"])[:80])))
        return
    try:
        a = active_conf()
        mark = a.get("SWITCH_MARK") or os.path.join(C["RUN_DIR"], "switching")
        if os.path.exists(mark):  # the owner is switching projects: nothing runs; board wait waits it out
            if (req["argv"] or [""])[0] != "wait":
                frame(conn, b"O", b"REFUSED: the owner is switching projects: board wait\n")
                frame(conn, b"X", b"1")
                log("board user=%s cmd=%s refused (switching)" % (user, (req["argv"] or ["-"])[0][:20]))
                return
            t1 = time.time()
            while os.path.exists(mark) and time.time() - t1 < 600 and not meltdown.locked(CONF):
                time.sleep(1)
            a = active_conf()
    except projects.ProjectError as e:
        frame(conn, b"O", ("REFUSED: %s; the owner runs: board project list --owner\n" % e).encode())
        frame(conn, b"X", b"1")
        return
    env = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": os.path.dirname(a["BOARD_DB"]), "PYTHONDONTWRITEBYTECODE": "1",
           "BOARD_DB": a["BOARD_DB"], "BOARD_ROOT": a["PROJECT"], "BOARD_OUT": a["BOARD_OUT"],
           "BOARD_IDENTITIES": meltdown.path(CONF, "identities.db"),
           "BOARD_HARDENED": "1", "BOARD_PEER_USER": user, "BOARD_PRESENTED_ID": presented,
           "BOARD_RUNNER": os.path.join(C["RUNNER_DIR"], "runner.sock")}
    env.update(git_safe_env(a))
    # always: without git set up the board tests on and merges into its own main copy (gitops.main_dir)
    env["BOARD_GIT"] = os.path.join(C["RUNNER_DIR"], "git.sock")
    if a.get("SWITCH_NOTICE") and os.path.isfile(a["SWITCH_NOTICE"]):
        env["BOARD_SWITCH_NOTICE"] = a["SWITCH_NOTICE"]
    if a.get("PROJECT_NAME"):
        env["BOARD_PROJECT_NAME"] = a["PROJECT_NAME"]
    if a.get("PUSH_SOCKET"):
        env["BOARD_SETUP_PC"] = "1"  # the help names the setup container's commands
    cenv = req.get("env") if isinstance(req.get("env"), dict) else {}
    for k in CLIENT_ENV:
        if isinstance(cenv.get(k), str) and len(cenv[k]) < 100:
            env[k] = cenv[k]
    su, sg = ids_of(C["SERVICE_USER"])
    t0 = time.time()
    tell("start", id=os.getpid(), who=who if uid == 0 else agent_name(user), uid=uid, cmd=(req["argv"] or ["-"])[0][:20],
         words=meltdown.words(req["argv"]))
    held = guard(su, sg, lambda path, argv: path in PROGRAMS, uid or None)
    p = subprocess.Popen([sys.executable, os.path.join(C["CODE"], "board.py")] + req["argv"], cwd=a["PROJECT"],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         user=su, group=sg, extra_groups=[project_gid()], start_new_session=True, close_fds=True,
                         preexec_fn=held.lock if held else None)
    out = p.stdout.fileno()
    gone = told = moved = False
    while True:
        r, _, _ = select.select([out, conn], [], [], 1)
        if req["argv"][:1] == ["wait"] and os.path.exists(mark):
            moved = True
            break
        if meltdown.locked(CONF):  # tripped while this command ran: stop it too
            told = gone = True
            break
        if conn in r:
            try:
                if not conn.recv(1):
                    gone = True
            except OSError:
                gone = True
            if gone:
                break
        if out in r:
            data = os.read(out, 65536)
            if not data:
                break
            try:
                frame(conn, b"O", data)
            except OSError:
                gone = True
                break
    if gone or moved:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
    rc = p.wait()
    tell("end", id=os.getpid())
    if moved and not meltdown.locked(CONF):
        log("board user=%s cmd=wait made room for a project switch after %.1f s" % (user, time.time() - t0))
        return True
    try:
        if told or meltdown.locked(CONF):  # tripped while it ran, perhaps by this very command
            frame(conn, b"O", lock_text(uid).encode())
            rc = 1
        elif rc == -signal.SIGTERM and not gone:  # stop() below
            frame(conn, b"O", b"The board's service was restarted while this ran: give the command again.\n")
            rc = 1
        frame(conn, b"X", str(rc).encode())
    except OSError:
        pass
    log("board user=%s cmd=%s rc=%d secs=%.1f%s" % (user, (req["argv"] or ["-"])[0][:20], rc, time.time() - t0,
                                                      " (client left)" if gone else ""))


def agent_name(user):
    """The board's name for an OS user."""
    try:
        con = meltdown.open_db(meltdown.path(CONF, "identities.db"))
        try:
            row = con.execute("SELECT name FROM identities WHERE os_user=?", (user,)).fetchone()
        finally:
            con.close()
        return row["name"] if row else user
    except sqlite3.Error:
        return user


def clamp_timeout(v):
    try:
        t = float(v or 120)
    except (TypeError, ValueError):
        raise ValueError("bad timeout")
    if t != t:  # NaN
        raise ValueError("bad timeout")
    return min(max(t, MIN_TIMEOUT), MAX_TIMEOUT)


def make_subreaper():
    """This handler process adopts every orphan of its check (even one that left the group with setsid), so the end
    of the run can find them all. Linux only; best effort."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        pass


def descendants(root):
    """Pids below `root` in the process tree (from /proc/<pid>/stat, which anyone may read)."""
    kids = {}
    try:
        names = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return []
    for d in names:
        try:
            with open("/proc/%s/stat" % d) as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(d))
    out, todo = [], [root]
    while todo:
        for k in kids.get(todo.pop(), []):
            out.append(k)
            todo.append(k)
    return out


def reap_run(pgid, keep=()):
    """Kill what is left of one check: its process group and everything below this handler process (this process
    is the subreaper of its own check). Best effort; never touches another run, each runs in its own handler."""
    for _ in range(5):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
        found = [x for x in descendants(os.getpid()) if x not in keep]
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                os.waitpid(pid, os.WNOHANG)  # an adopted orphan is our child: do not leave a zombie
            except OSError:
                pass
        if not found:
            break
        time.sleep(0.05)


def handle_runner(conn, uid):
    su, _ = ids_of(C["SERVICE_USER"])
    if uid != su:
        log("runner refused uid=%d" % uid)
        watch(conn, uid, "runner")
        return
    if watch(conn, uid, "runner"):
        drain(conn)
        conn.sendall(json.dumps({"rc": 126, "out": "the board is locked"}).encode())
        return
    cwd = None
    run_id = ""
    try:
        req = read_request(conn)
        a = active_conf()
        review = str(req.get("review") or "")
        if review:  # a reviewer's command, in its own copy kept for the whole review (never the project)
            if req.get("end"):
                gitops.review_end(git_conf(a), review, str(req.get("run") or "") or None)
                conn.sendall(json.dumps({"rc": 0, "out": ""}).encode())
                return
            # with git set up the copy comes only from the test copy of the held bytes, never the shared folder
            cwd = gitops.review_dir(git_conf(a), review, str(req.get("run") or "") or None,
                                    None if (git_ready(a) or req.get("run")) else a["PROJECT"])
        argv = req["argv"]
        timeout = clamp_timeout(req.get("timeout"))
        if not argv:
            raise ValueError("empty command")
        if not review:
            run_id = req.get("run") or ""
            cwd = gitops.fresh_work_dir(git_conf(a), run_id) if run_id else a["PROJECT"]
    except (ValueError, OSError, KeyError, TypeError, socket.timeout, gitops.GitopsError) as e:
        conn.sendall(json.dumps({"rc": 126, "out": "bad runner request: %s" % e}).encode())
        return
    xu, xg = ids_of(C["SANDBOX_USER"])
    make_subreaper()
    p, began = None, time.monotonic()
    home = None
    try:
        # a fresh private HOME for this one check: nothing a check writes survives to the next check, and nothing
        # HOME-based (user site-packages, global git/npm config) is read
        home = tempfile.mkdtemp(prefix="check-home-")
        os.chown(home, xu, xg)
        os.chmod(home, 0o700)
        env = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": home, "CI": "1", "PYTHONNOUSERSITE": "1",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "XDG_CONFIG_HOME": home,
               "npm_config_userconfig": "/dev/null"}
        env.update(git_safe_env(a))
        t0 = time.time()
        try:
            p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, user=xu, group=xg, extra_groups=[],
                                 start_new_session=True, close_fds=True,
                                 # 2026-12-17: agent-written code cannot reach the internet (setup/netguard.py)
                                 preexec_fn=netguard.lock if netguard.wanted(C) else netguard.mark)
        except FileNotFoundError:
            conn.sendall(json.dumps({"rc": 127, "out": "command not found: %s" % argv[0]}).encode())
            return
        except OSError as e:
            conn.sendall(json.dumps({"rc": 126, "out": str(e)}).encode())
            return
        except subprocess.SubprocessError as e:  # the network lock failed: the check never runs unlocked
            conn.sendall(json.dumps({"rc": 126, "out": "the check was not run: %s (the owner allows the network "
                                                       "with AGENT_NETWORK=on in board.env)" % e}).encode())
            return
        finish_check(conn, p, argv, timeout, t0, began)
    finally:
        if p is not None:  # also on an exception or a client that went away: nothing of this run outlives it
            reap_run(p.pid, keep=(p.pid,))
        if home:
            shutil.rmtree(home, ignore_errors=True)
        if run_id and cwd:
            shutil.rmtree(cwd, ignore_errors=True)


def finish_check(conn, p, argv, timeout, t0, began):
    try:
        data, _ = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        reap_run(p.pid, keep=(p.pid,))
        try:
            p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        rc, data = 124, ("timed out after %d s" % timeout).encode()
    text = data[-MAX_CHECK_OUTPUT:].decode("utf-8", "replace")
    if meltdown.locked(CONF):
        rc, text = 126, "the board is locked"
    else:
        tell("ran", id=command_of(peer(conn)[0]), rc=rc, secs=time.monotonic() - began)  # before the answer: the ledger may name this check from now on
    conn.sendall(json.dumps({"rc": rc, "out": text}).encode())
    log("check as sandbox cmd=%s rc=%d secs=%.1f" % (os.path.basename(argv[0])[:20], rc, time.time() - t0))


@contextlib.contextmanager
def one_at_a_time(op):
    """Two modules that pass at the same moment go to main one after the other: they share the board's copy of it."""
    if op not in ("commit-push", "merge-local", "sync", "main-init", "export-audit"):
        yield
        return
    with open(os.path.join(C["RUNNER_DIR"], "main.lock"), "w") as f:
        end = time.monotonic() + 300
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise gitops.GitopsError("another module is on its way to main since minutes")
                time.sleep(0.05)
        yield


def handle_git(conn, uid):
    su, _ = ids_of(C["SERVICE_USER"])
    if uid != su:
        log("git refused uid=%d" % uid)
        watch(conn, uid, "git")
        return
    if watch(conn, uid, "git"):
        drain(conn)
        conn.sendall(json.dumps({"ok": False, "error": "the board is locked"}).encode())
        return
    t0 = time.time()
    op, turn = "?", contextlib.ExitStack()
    try:
        req = read_json(conn)
        op = str(req.get("op"))[:20]
        turn.enter_context(one_at_a_time(op))
        if op in ("commit-push", "merge-local") and meltdown.enabled(CONF):
            who, key, c = asker(peer(conn)[0]), str(req.get("key") or ""), git_conf()
            files = gitops.manifest(c, key)["files"]
            made = os.stat(os.path.join(c["HELD_DIR"], gitops.check_key(key), "manifest.json")).st_mtime
            why = meltdown.unreviewed(board_db(), key, sorted(files), made, by_owner=who == 0)
            if why:
                trip("work was on its way to main, but " + why, "the last step before main", peer(conn)[0], uid, agent=who or None)
            if why or not confirmed():
                raise gitops.GitopsError("the board is locked" if meltdown.locked(CONF) else
                                         "the tripwire's watcher does not answer, so nothing was pushed: try again")
        gitops.GUARD = lambda who: guard(who[0], who[1], git_programs, asker(peer(conn)[0]) or None)
        res = dict(gitops.dispatch(git_conf(), req), ok=True)
    except (gitops.GitopsError, ValueError, OSError, KeyError, TypeError, socket.timeout) as e:
        res = {"ok": False, "error": gitops.redact(git_conf(), str(e))}
    finally:
        turn.close()
    conn.sendall(json.dumps(res).encode())
    log("git op=%s ok=%s state=%s secs=%.1f" % (op, res.get("ok"), res.get("state", "-"), time.time() - t0))


def command_of(pid):
    """The board command (its handler) that this process belongs to: an ancestor of it. None: no board command."""
    return next((x["pid"] for x in meltdown.lineage(pid) if CHILDREN.get(x["pid"], (False,))[0]), None)


def asker(pid):
    """The user who gave the board command this process belongs to, or None."""
    return CHILDREN.get(command_of(pid), (None, None))[1]


def start_watcher(service):
    """Returns after its first look: what is written from then on, it checks. Nobody can slip something in before."""
    LOOKED[:8] = struct.pack("d", 0.0)
    pid = os.fork()
    if pid == 0:
        try:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            meltdown.watch(CONF, service, PIPE[0], board_db, log, lambda at: LOOKED.__setitem__(slice(8), struct.pack("d", at)))
        finally:
            os._exit(1)
    end = time.monotonic() + 3
    while LOOKED[:8] == bytes(8) and time.monotonic() < end:
        time.sleep(0.01)
    return pid


def winding_down(children, since):
    """The service stops, but what runs may end first (a push above all), for a few seconds; who only waits for news is
    sent away at once. The next service must not start before: its watcher never heard of these commands. False: done."""
    passed = time.monotonic() - since
    if passed > 10 or not any(on_board for on_board, _ in children.values()):
        meltdown.halt(os.getpid())
        return False
    for x in [int(n) for n in os.listdir("/proc") if n.isdigit()]:
        p = meltdown.proc(x)
        if p and p["uid"] != 0 and p["ppid"] in children and (passed > 8 or "wait" in meltdown.cmdline(x)[2:5]):
            try:
                os.kill(x, signal.SIGTERM)
            except OSError:
                pass
    return True


def listen(path, group, mode):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        s.bind(path)
    finally:
        os.umask(old)
    os.chown(path, 0, grp.getgrnam(group).gr_gid)
    os.chmod(path, mode)
    s.listen(64)
    return s


def admit(children, on_board, uid):
    """Admission control. An enrolled agent uid gets PER_UID_MAX simultaneous board requests, and together agents
    cannot take the slots kept for the owner (uid 0) and for the runner/git sockets of boardsvc."""
    n = len(children)
    if on_board and uid != 0:
        mine = sum(1 for b, u in children.values() if b and u == uid)
        agents = sum(1 for b, u in children.values() if b and u != 0)
        return mine < PER_UID_MAX and agents < MAX_CHILDREN - RESERVE_ROOT - RESERVE_SVC
    if on_board:  # the owner
        return n < MAX_CHILDREN - RESERVE_SVC + RESERVE_ROOT
    return n < MAX_CHILDREN + RESERVE_SVC  # the runner and git sockets of boardsvc


def main():
    if os.geteuid() != 0:
        raise SystemExit("boardd runs as root (it drops to boardsvc and sandbox for the real work)")
    C.update(load_conf())
    projects.identities(projects.load(CONF))  # an older install: its list moves out of the project's board now
    global WHO, PIPE, GUARDED
    GUARDED = execguard.supported()
    make_subreaper()  # a program whose parent is gone stays below the service: the tripwire sees where it belongs
    WHO = meltdown.Who(CONF, os.getpid())
    PIPE = os.pipe()
    watcher = start_watcher(os.getpid())
    board = listen(os.path.join(C["RUN_DIR"], "board.sock"), C["USERS_GROUP"], 0o660)
    svc_group = grp.getgrgid(pwd.getpwnam(C["SERVICE_USER"]).pw_gid).gr_name
    runner = listen(os.path.join(C["RUNNER_DIR"], "runner.sock"), svc_group, 0o660)
    gitsock = listen(os.path.join(C["RUNNER_DIR"], "git.sock"), svc_group, 0o660)
    handlers = {board: handle_board, runner: handle_runner, gitsock: handle_git}
    children = CHILDREN
    bell, ring = os.pipe()
    stopping = None

    def stop(*_):
        os.write(ring, b"x")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("started pid=%d%s" % (os.getpid(), "" if GUARDED else ", this kernel cannot hold program starts"))
    while True:
        r, _, _ = select.select(list(handlers) + [bell], [], [], 0.05 if stopping else 1)
        if bell in r:
            r.remove(bell)
            os.read(bell, 64)
            if not stopping:  # no new command; checks and git stay reachable for those that still run
                stopping = time.monotonic()
                os.unlink(board.getsockname())
                del handlers[board]
                r = [x for x in r if x is not board]
                board.close()
        if stopping and not winding_down(children, stopping):
            os.kill(watcher, signal.SIGKILL)
            for s in handlers:
                os.unlink(s.getsockname())
            log("stopped")
            return
        if meltdown.proc(watcher, "tT") and meltdown.enabled(CONF) and not meltdown.locked(CONF):
            meltdown.trip(CONF, board_db(), "the watcher was frozen by somebody", "the service", None, None)
            log("MELTDOWN the watcher was frozen by somebody")
            os.kill(watcher, signal.SIGKILL)
            os.waitpid(watcher, 0)  # taken away here: the loop below would report it as somebody else's work
            watcher = start_watcher(os.getpid())
        while True:  # reap finished handlers
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if not pid:
                break
            children.pop(pid, None)
            if pid == watcher:  # only root can stop it, and only the service may
                if meltdown.enabled(CONF):
                    meltdown.trip(CONF, board_db(), "the watcher was stopped by somebody else", "the service", None, None)
                    log("MELTDOWN the watcher was stopped by somebody else")
                watcher = start_watcher(os.getpid())
        for s in r:
            try:
                conn, _ = s.accept()
            except OSError:
                continue
            try:
                _, puid, _ = peer(conn)
            except OSError:
                conn.close()
                continue
            if not admit(children, s is board, puid):
                log("busy: dropped a connection from uid=%d" % puid)
                conn.close()
                continue
            try:
                pid = os.fork()
            except OSError as e:  # out of processes or memory: drop this connection, keep the service
                log("fork failed: %s" % e)
                conn.close()
                continue
            if pid == 0:
                code = 0
                try:
                    for x in handlers:
                        if x is not s:
                            x.close()
                    signal.signal(signal.SIGTERM, signal.SIG_DFL)
                    _, uid, _ = peer(conn)
                    handlers[s](conn, uid)
                except Exception as e:  # never take the service down
                    log("handler error: %s" % type(e).__name__)
                    code = 1
                finally:
                    try:
                        conn.close()
                    finally:
                        os._exit(code)
            children[pid] = (s is board, puid)
            conn.close()


if __name__ == "__main__":
    if sys.argv[1:2] == ["dashboard"]:
        sys.exit(dashboard(sys.argv[2], sys.argv[3:]))
    main()
