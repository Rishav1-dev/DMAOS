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
      the module's files), otherwise in the project folder. The sandbox user never gets the project group.

  git socket (R7; root:boardsvc 0660; only boardsvc may use it)
      The board's file and git work (setup/gitops.py): test copies, held bytes, commit and push as gitsvc with the
      token only gitsvc can read, and the shared folder's pointer move as gitsync.

The service never prints or logs an ID. Its log holds the OS user, the command name and the exit code.
"""
import grp
import json
import os
import pwd
import select
import signal
import socket
import struct
import subprocess
import sys
import shutil
import time

import gitops
import projects

CONF = os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env")
MAX_CHILDREN = 32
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
    conn.settimeout(10)
    buf = b""
    while b"\n" not in buf:
        chunk = conn.recv(65536)
        if not chunk:
            break
        buf += chunk
        if len(buf) > MAX_REQUEST:
            raise ValueError("request too large")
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
    # install older than R7 does not name them in board.env (found in the live trial: test copies stayed root's)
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
              # an install older than R7 has no such keys: never default to root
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


def handle_board(conn, uid):
    try:
        user = pwd.getpwuid(uid).pw_name
    except KeyError:
        user = ""
    extra = [x.strip() for x in C.get("ALLOWED_USERS", "").split(",") if x.strip()]  # tests only
    allowed = uid == 0 or (user and (user in grp.getgrnam(C["USERS_GROUP"]).gr_mem or user in extra))
    if not allowed:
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
            while os.path.exists(mark) and time.time() - t1 < 600:
                time.sleep(1)
            a = active_conf()
    except projects.ProjectError as e:
        frame(conn, b"O", ("REFUSED: %s; the owner runs: board project list --owner\n" % e).encode())
        frame(conn, b"X", b"1")
        return
    env = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": os.path.dirname(a["BOARD_DB"]), "PYTHONDONTWRITEBYTECODE": "1",
           "BOARD_DB": a["BOARD_DB"], "BOARD_ROOT": a["PROJECT"], "BOARD_OUT": a["BOARD_OUT"],
           "BOARD_HARDENED": "1", "BOARD_PEER_USER": user, "BOARD_PRESENTED_ID": presented,
           "BOARD_RUNNER": os.path.join(C["RUNNER_DIR"], "runner.sock")}
    env.update(git_safe_env(a))
    if git_ready(a):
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
    p = subprocess.Popen([sys.executable, os.path.join(C["CODE"], "board.py")] + req["argv"], cwd=a["PROJECT"],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         user=su, group=sg, extra_groups=[project_gid()], start_new_session=True, close_fds=True)
    out = p.stdout.fileno()
    gone = False
    while True:
        r, _, _ = select.select([out, conn], [], [])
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
    try:
        frame(conn, b"X", str(rc).encode())
    except OSError:
        pass
    log("board user=%s cmd=%s rc=%d secs=%.1f%s" % (user, (req["argv"] or ["-"])[0][:20], rc, time.time() - t0,
                                                      " (client left)" if gone else ""))


def handle_runner(conn, uid):
    su, _ = ids_of(C["SERVICE_USER"])
    if uid != su:
        log("runner refused uid=%d" % uid)
        return
    try:
        req = read_request(conn)
        argv = req["argv"]
        timeout = float(req.get("timeout") or 120)
        if not argv:
            raise ValueError("empty command")
        run_id = req.get("run") or ""
        a = active_conf()
        cwd = gitops.fresh_work_dir(git_conf(a), run_id) if run_id else a["PROJECT"]
    except (ValueError, OSError, KeyError, TypeError, socket.timeout, gitops.GitopsError) as e:
        conn.sendall(json.dumps({"rc": 126, "out": "bad runner request: %s" % e}).encode())
        return
    xu, xg = ids_of(C["SANDBOX_USER"])
    home = pwd.getpwnam(C["SANDBOX_USER"]).pw_dir
    env = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": home, "CI": "1"}
    env.update(git_safe_env(a))
    t0 = time.time()
    try:
        try:
            p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, user=xu, group=xg, extra_groups=[],
                                 start_new_session=True, close_fds=True)
        except FileNotFoundError:
            conn.sendall(json.dumps({"rc": 127, "out": "command not found: %s" % argv[0]}).encode())
            return
        except OSError as e:
            conn.sendall(json.dumps({"rc": 126, "out": str(e)}).encode())
            return
        finish_check(conn, p, argv, timeout, t0)
    finally:
        if run_id:
            shutil.rmtree(cwd, ignore_errors=True)


def finish_check(conn, p, argv, timeout, t0):
    try:
        data, _ = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        rc, data = 124, ("timed out after %d s" % timeout).encode()
    text = data[-MAX_CHECK_OUTPUT:].decode("utf-8", "replace")
    conn.sendall(json.dumps({"rc": rc, "out": text}).encode())
    log("check as sandbox cmd=%s rc=%d secs=%.1f" % (os.path.basename(argv[0])[:20], rc, time.time() - t0))


def handle_git(conn, uid):
    su, _ = ids_of(C["SERVICE_USER"])
    if uid != su:
        log("git refused uid=%d" % uid)
        return
    t0 = time.time()
    op = "?"
    try:
        req = read_json(conn)
        op = str(req.get("op"))[:20]
        res = dict(gitops.dispatch(git_conf(), req), ok=True)
    except (gitops.GitopsError, ValueError, OSError, KeyError, TypeError, socket.timeout) as e:
        res = {"ok": False, "error": gitops.redact(git_conf(), str(e))}
    conn.sendall(json.dumps(res).encode())
    log("git op=%s ok=%s state=%s secs=%.1f" % (op, res.get("ok"), res.get("state", "-"), time.time() - t0))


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


def main():
    if os.geteuid() != 0:
        raise SystemExit("boardd runs as root (it drops to boardsvc and sandbox for the real work)")
    C.update(load_conf())
    board = listen(os.path.join(C["RUN_DIR"], "board.sock"), C["USERS_GROUP"], 0o660)
    svc_group = grp.getgrgid(pwd.getpwnam(C["SERVICE_USER"]).pw_gid).gr_name
    runner = listen(os.path.join(C["RUNNER_DIR"], "runner.sock"), svc_group, 0o660)
    gitsock = listen(os.path.join(C["RUNNER_DIR"], "git.sock"), svc_group, 0o660)
    handlers = {board: handle_board, runner: handle_runner, gitsock: handle_git}
    children = set()

    def stop(*_):
        for s in (board, runner, gitsock):
            try:
                os.unlink(s.getsockname())
            except OSError:
                pass
        log("stopped")
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("started pid=%d" % os.getpid())
    while True:
        r, _, _ = select.select([board, runner, gitsock], [], [], 5)
        while children:  # reap finished handlers
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                children.clear()
                break
            if not pid:
                break
            children.discard(pid)
        for s in r:
            conn, _ = s.accept()
            if len(children) >= MAX_CHILDREN:
                conn.close()
                continue
            pid = os.fork()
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
            children.add(pid)
            conn.close()


if __name__ == "__main__":
    main()
