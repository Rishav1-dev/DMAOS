#!/usr/bin/env python3
"""dmaos-connect - how one AI tool session reaches DMAOS.  MIT License.

An MCP client (for example Claude Code started in the repo's agent/ folder) runs
    docker exec -i <container> dmaos-connect [TOOL] [--agent AN]
once per session. This runs as root for a moment only: it picks the session's agent, records the session, tells the
board, then becomes that agent's Linux user for good and runs the MCP server (mcp_server.py) as that user. No sign-in
or account data passes through here: the AI tool signs in by itself, on the user's machine.

Which agent: a dropped agent that still holds claimed work comes back as itself (the one waiting longest first);
otherwise a free agent; otherwise a new one (setup.sh add-agent), up to MAX_AGENTS (default and most: 9).
--agent AN asks for that agent (refused while another session is AN). Agents never run this: it is root-only.
"""
import fcntl
import os
import pwd
import re
import resource
import shlex
import socket
import sqlite3
import subprocess
import sys

AGENT_NPROC = 100  # most processes one agent user may have
HERE = os.path.dirname(os.path.abspath(__file__))


def code_dir(conf):
    """The installed board code (CODE in board.env): projects.py lives in its setup/ folder."""
    try:
        for line in open(conf, encoding="utf-8"):
            if line.startswith("CODE="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return "/opt/dmaos"


def load_projects(conf):
    sys.path[:0] = [HERE, os.path.join(code_dir(conf), "setup")]
    import projects  # noqa: E402  (the active project's paths)
    return projects

AGENT_RE = re.compile(r"^agent([1-9])$")
LABEL_RE = re.compile(r"^A([1-9])$")


def label(user):
    return "A" + AGENT_RE.match(user).group(1)


def user_of(lbl):
    m = LABEL_RE.match(lbl or "")
    return "agent" + m.group(1) if m else None


def pick_slot(agents, live, holding, cap, want=None):
    """-> (user, how): how is chosen, resume, free or new; (None, busy|full) when there is none.
    agents: existing agent users in order; live: users with a session now; holding: {user: when its oldest held
    work started} for agents holding claimed work; cap: most agents; want: a user asked for with --agent."""
    if want:
        return (None, "busy") if want in live else (want, "chosen")
    dropped = [u for u in agents if u not in live and u in holding]
    if dropped:
        return min(dropped, key=lambda u: holding[u]), "resume"
    for u in agents:
        if u not in live:
            return u, "free"
    for n in range(1, cap + 1):
        if "agent%d" % n not in agents:
            return "agent%d" % n, "new"
    return None, "full"


def holding(db):
    """{user: oldest start} of agents holding claimed work or a review (sub-agents count for their family)."""
    out = {}
    if not os.path.isfile(db):
        return out
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    try:
        rows = con.execute("SELECT status, owner, reviewer, claimed_at, stage_at FROM tasks "
                           "WHERE status IN ('claimed', 'testing')").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    for status, owner, reviewer, claimed_at, stage_at in rows:
        who, when = (owner, claimed_at) if status == "claimed" else (reviewer, stage_at)
        u = user_of((who or "").split(".")[0])
        if u:
            out[u] = min(out.get(u, float("inf")), when or 0)
    return out


def proc_id(pid):
    """(uid, start time in clock ticks since boot) of a process: a reused pid has another start time."""
    uid = os.stat("/proc/%d" % pid).st_uid
    with open("/proc/%d/stat" % pid) as f:
        start = f.read().rsplit(")", 1)[1].split()[19]
    return uid, start


def live_sessions(folder):
    """Users whose recorded session process is still running the MCP server: the lease holds the pid and its start
    time; it counts only if that process has the same start time, the agent's uid (or root, in the instant before the drop)
    and the MCP server cmdline."""
    out = set()
    for name in os.listdir(folder):
        if not AGENT_RE.match(name):
            continue
        try:
            parts = open(os.path.join(folder, name)).read().split()
            pid = int(parts[0])
            uid, start = proc_id(pid)
            agent_uid = pwd.getpwnam(name).pw_uid
            if len(parts) > 1:
                # the same process (pid and start time) is the session: the lease was written by that very process
                # just before it became the MCP server. Its command line is NOT checked: Linux frees the slot lock in
                # the middle of that exec, before the new command line is filled in, so a session waiting on the
                # lock could read it empty and take this agent too. It is still root for a
                # moment (the exec into setpriv, before it drops to the agent): that window counts as the session too
                if parts[1] == start and uid in (agent_uid, 0):
                    out.add(name)
                continue
            if uid != agent_uid:  # an old lease without a start time: only the agent's own process counts
                continue
            if b"mcp_server" in open("/proc/%d/cmdline" % pid, "rb").read():
                out.add(name)
        except (OSError, ValueError, IndexError, KeyError):
            pass
    return out


def die(msg):
    sys.stderr.write("dmaos-connect: %s\n" % msg)
    sys.exit(1)


NO_GUARD = "could not lock the agent out of the network (%s); the owner allows the network with AGENT_NETWORK=on in board.env"


def become(pw, guard, argv, **env):
    """Root turns into this user for good and starts the program, with a clean environment. In one step: setpriv holds
    root's rights under the new user for a moment, which is just what a break-in looks like (setup/meltdown.py)."""
    os.initgroups(pw.pw_name, pw.pw_gid)
    os.setresgid(pw.pw_gid, pw.pw_gid, pw.pw_gid)
    os.setresuid(pw.pw_uid, pw.pw_uid, pw.pw_uid)  # the kernel takes root's rights away with it
    try:
        guard()
    except OSError as e:
        die(NO_GUARD % e)
    keep = {"TERM": os.environ["TERM"]} if os.environ.get("TERM") else {}
    os.execve(argv[0], argv, dict(keep, HOME=pw.pw_dir, SHELL=pw.pw_shell or "/bin/sh", USER=pw.pw_name, LOGNAME=pw.pw_name,
                                  PATH="/usr/local/bin:/bin:/usr/bin", LANG="C.UTF-8", **env))


def main(argv):
    if os.geteuid() != 0:
        die("dmaos-connect runs as root (started by docker exec from the PC); agents cannot start sessions")
    tool, want_label, rest = "agent", None, list(argv)
    while rest:
        x = rest.pop(0)
        if x == "--agent" and rest:
            want_label = rest.pop(0)
        elif not x.startswith("-"):
            tool = re.sub(r"[^A-Za-z0-9_.-]", "", x)[:20] or "agent"
    want = None
    if want_label:
        want = user_of(want_label)
        if not want:
            die("--agent takes a label A1 to A9, not %r" % want_label)
    conf = os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env")
    projects = load_projects(conf)
    c = projects.load(conf)
    cap = min(max(int(c.get("MAX_AGENTS") or 9), 1), 9)

    def exists(u):
        try:
            pwd.getpwnam(u)
            return True
        except KeyError:
            return False
    named = c.get("AGENTS", "").split()
    if c.get("STATE_DIR"):  # with compose board.env is fixed and the image has all nine users: an ID says who joined
        named += ["agent%d" % n for n in range(1, 10) if os.path.isfile(os.path.join(c["ID_DIR"], "agent%d.id" % n))]
    agents = [u for u in sorted(set(named)) if AGENT_RE.match(u) and exists(u)]
    folder = os.path.join(c.get("RUN_DIR", "/run/dmaos"), "sessions")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lock = open(os.path.join(folder, ".lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # two sessions starting at once never get the same agent
    p = projects.service_env(c)  # under the lock: on a new board it creates the project registry once
    user, how = pick_slot(agents, live_sessions(folder), holding(p["BOARD_DB"]), cap, want)
    if user is None:
        die("%s is connected already (another session is that agent)" % want_label if how == "busy"
            else "all %d agent slots are in use (MAX_AGENTS)" % cap)
    if user not in agents:
        cmd = shlex.split(c["ADD_AGENT_CMD"]) if c.get("ADD_AGENT_CMD") else \
            ["sh", os.path.join(c["CODE"], "setup", "setup.sh"), "add-agent", user, "--yes"]
        if subprocess.call(cmd + ([user] if c.get("ADD_AGENT_CMD") else []), stdout=sys.stderr) != 0:
            die("could not create %s" % user)
        how = "new"
    with open(os.path.join(folder, user), "w") as f:
        # exec keeps this pid and its start time: the lease lives exactly as long as the session
        f.write("%d %s" % (os.getpid(), proc_id(os.getpid())[1]))
    # the lock stays held until the exec below (Python's files close on exec): until then this lease's process is
    # not yet the MCP server, so a session starting now must wait instead of seeing this agent as free
    try:
        projects.board_admin(c, p, ["admin", "joined", label(user), "--how", how, "--tool", tool])
    except Exception as e:  # noqa: BLE001  the session still works; the owner just misses one notice
        sys.stderr.write("dmaos-connect: could not tell the board: %s\n" % e)
    sys.stderr.write("dmaos-connect: this session is %s (%s, %s)\n" % (label(user), tool, how))
    sys.stderr.flush()
    pw = pwd.getpwnam(user)
    os.chdir(p["PROJECT"])
    try:  # the agent's processes (the session and what it starts) cannot fork-bomb the container
        resource.setrlimit(resource.RLIMIT_NPROC, (AGENT_NPROC, AGENT_NPROC))
    except (ValueError, OSError) as e:
        sys.stderr.write("dmaos-connect: could not limit processes: %s\n" % e)
    mcp = c.get("MCP_SERVER", "/usr/local/lib/dmaos/mcp_server.py")
    # The agent's shell runs as agentN-run, never as agentN: that user can write the project but is not in
    # boardusers, so code the agent runs (often written by another agent) cannot reach the board as this agent.
    run_user = user + "-run"
    try:
        rpw = pwd.getpwnam(run_user)
    except KeyError:
        die("%s is missing (this agent's shell commands run as that user): the owner runs "
            "setup.sh install, or board agent add %s --owner" % (run_user, user))
    try:  # 2026-12-17: the session and all it starts cannot reach the internet (setup/netguard.py)
        import netguard
        guard = netguard.lock if netguard.wanted(c) else netguard.mark
    except (ImportError, OSError) as e:
        die(NO_GUARD % e)
    mine, theirs = socket.socketpair()
    ready, started = os.pipe()  # closes by itself when the shell helper runs
    if os.fork() == 0:
        try:
            lock.close()  # only the session itself holds the slot lock, exactly as long as before
            mine.close()
            os.set_inheritable(theirs.fileno(), True)
            become(rpw, guard, [sys.executable, "-I", mcp, "--shell-helper", str(theirs.fileno())],
                   DMAOS_PROJECT=p["PROJECT"])
        finally:
            os._exit(127)
    theirs.close()
    os.close(started)
    os.read(ready, 1)  # first the helper, then the session: an agent's program never has a child that is still root
    os.close(ready)
    os.set_inheritable(mine.fileno(), True)
    become(pw, guard, [sys.executable, "-I", mcp], DMAOS_PROJECT=p["PROJECT"],
           DMAOS_BOARD_CMD=c.get("BOARD_CMD", "/usr/local/bin/board"), DMAOS_SHELL_FD=str(mine.fileno()))


if __name__ == "__main__":
    main(sys.argv[1:])
