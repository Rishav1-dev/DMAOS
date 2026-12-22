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
import json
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
    trip(why, "a call to the %s socket" % sock, pid, uid, chain=chain, agent=(WHO.behind(chain) or asker(pid) or None) if chain else None,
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


def guard(uid, gid, allowed, agent=None):
    """Holds every program start of a service user until it is checked. None while the tripwire is off."""
    if not (GUARDED and meltdown.enabled(CONF)):
        return None

    def bad(pid, path, argv):
        trip("%s was made to start a program it never starts" % meltdown.user_of(uid), "a program start", pid, uid, path,
             agent=agent, detail=[x[:300] for x in argv])
    return execguard.Guard(uid, gid, allowed, bad)


def new_id(name, presented):
    """A new ID for an agent: root's work, but only the owner's decision. The watcher hears of it before it happens."""
    if meltdown.proof(CONF, presented) != "owner":
        return 1, "REFUSED: only the owner changes an ID, being root is not enough: board agent new-id %s --owner\n" % name[:20]
    a, su = active_conf(), C["SERVICE_USER"]
    env = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": "/root", "PYTHONDONTWRITEBYTECODE": "1", "BOARD_DB": a["BOARD_DB"],
           "BOARD_ROOT": a["PROJECT"], "BOARD_OUT": a["BOARD_OUT"], "BOARD_ID_DIR": C["ID_DIR"], "BOARD_OWNER_ID": presented,
           "BOARD_IDENTITIES": meltdown.path(CONF, "identities.db"), "DMAOS_CONFDIR": meltdown.folder(CONF)}
    tell("start", id=os.getpid(), who="owner", uid=0, at=time.time(), cmd="admin")
    p = subprocess.run([sys.executable, os.path.join(C["CODE"], "board.py"), "admin", "regen", name], env=env, text=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    tell("end", id=os.getpid(), at=time.time())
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
    cenv = req.get("env") if isinstance(req.get("env"), dict) else {}
    for k in CLIENT_ENV:
        if isinstance(cenv.get(k), str) and len(cenv[k]) < 100:
            env[k] = cenv[k]
    su, sg = ids_of(C["SERVICE_USER"])
    t0 = time.time()
    tell("start", id=os.getpid(), who=who if uid == 0 else agent_name(user), uid=uid, at=t0,
         cmd=(req["argv"] or ["-"])[0][:20])
    held = guard(su, sg, lambda path, argv: path in PROGRAMS, uid or None)
    p = subprocess.Popen([sys.executable, os.path.join(C["CODE"], "board.py")] + req["argv"], cwd=a["PROJECT"],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         user=su, group=sg, extra_groups=[project_gid()], start_new_session=True, close_fds=True,
                         preexec_fn=held.lock if held else None)
    out = p.stdout.fileno()
    gone = told = False
    while True:
        r, _, _ = select.select([out, conn], [], [], 1)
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
    if gone:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
    rc = p.wait()
    tell("end", id=os.getpid(), at=time.time())
    try:
        if told or meltdown.locked(CONF):  # tripped while it ran, perhaps by this very command
            frame(conn, b"O", lock_text(uid).encode())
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
    p, began = None, time.time()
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
        tell("ran", **{"from": began, "at": time.time(), "rc": rc})  # before the answer: the ledger may name this check from now on
    conn.sendall(json.dumps({"rc": rc, "out": text}).encode())
    log("check as sandbox cmd=%s rc=%d secs=%.1f" % (os.path.basename(argv[0])[:20], rc, time.time() - t0))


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
    op = "?"
    try:
        req = read_json(conn)
        op = str(req.get("op"))[:20]
        if op in ("commit-push", "merge-local") and meltdown.enabled(CONF) and asker(peer(conn)[0]) != 0:
            why = meltdown.unreviewed(board_db(), str(req.get("key") or ""))
            if why:
                trip("work was on its way to main, but " + why, "the last step before main", peer(conn)[0], uid,
                     agent=asker(peer(conn)[0]))
                raise gitops.GitopsError("the board is locked")
        gitops.GUARD = lambda who: guard(who[0], who[1], git_programs, asker(peer(conn)[0]) or None)
        res = dict(gitops.dispatch(git_conf(), req), ok=True)
    except (gitops.GitopsError, ValueError, OSError, KeyError, TypeError, socket.timeout) as e:
        res = {"ok": False, "error": gitops.redact(git_conf(), str(e))}
    conn.sendall(json.dumps(res).encode())
    log("git op=%s ok=%s state=%s secs=%.1f" % (op, res.get("ok"), res.get("state", "-"), time.time() - t0))


def asker(pid):
    """The user whose board command this process belongs to: its handler is an ancestor. None: no board command."""
    return next((CHILDREN[x["pid"]][1] for x in meltdown.lineage(pid) if CHILDREN.get(x["pid"], (False,))[0]), None)


def start_watcher(service):
    pid = os.fork()
    if pid == 0:
        try:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            meltdown.watch(CONF, service, PIPE[0], board_db, log)
        finally:
            os._exit(1)
    return pid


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
    board = listen(os.path.join(C["RUN_DIR"], "board.sock"), C["USERS_GROUP"], 0o660)
    svc_group = grp.getgrgid(pwd.getpwnam(C["SERVICE_USER"]).pw_gid).gr_name
    runner = listen(os.path.join(C["RUNNER_DIR"], "runner.sock"), svc_group, 0o660)
    gitsock = listen(os.path.join(C["RUNNER_DIR"], "git.sock"), svc_group, 0o660)
    handlers = {board: handle_board, runner: handle_runner, gitsock: handle_git}
    children = CHILDREN
    global WHO, PIPE, GUARDED
    GUARDED = execguard.supported()
    make_subreaper()  # a program whose parent is gone stays below the service: the tripwire sees where it belongs
    WHO = meltdown.Who(CONF, os.getpid())
    PIPE = os.pipe()
    watcher = start_watcher(os.getpid())

    def stop(*_):
        os.kill(watcher, signal.SIGKILL)
        for s in handlers:
            try:
                os.unlink(s.getsockname())
            except OSError:
                pass
        log("stopped")
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("started pid=%d%s" % (os.getpid(), "" if GUARDED else ", this kernel cannot hold program starts"))
    while True:
        r, _, _ = select.select(list(handlers), [], [], 1)
        if meltdown.proc(watcher, "tT") and meltdown.enabled(CONF) and not meltdown.locked(CONF):
            meltdown.trip(CONF, board_db(), "the watcher was frozen by somebody", "the service", None, None)
            log("MELTDOWN the watcher was frozen by somebody")
            os.kill(watcher, signal.SIGKILL)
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
    main()
