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
import shlex
import sqlite3
import subprocess
import sys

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


def live_sessions(folder):
    """Users whose recorded session process is still running the MCP server."""
    out = set()
    for name in os.listdir(folder):
        if not AGENT_RE.match(name):
            continue
        try:
            pid = int(open(os.path.join(folder, name)).read().strip())
            if b"mcp_server" in open("/proc/%d/cmdline" % pid, "rb").read():
                out.add(name)
        except (OSError, ValueError):
            pass
    return out


def die(msg):
    sys.stderr.write("dmaos-connect: %s\n" % msg)
    sys.exit(1)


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
    agents = [u for u in c.get("AGENTS", "").split() if AGENT_RE.match(u) and exists(u)]
    folder = os.path.join(c.get("RUN_DIR", "/run/dmaos"), "sessions")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lock = open(os.path.join(folder, ".lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # two sessions starting at once never get the same agent
    p = projects.service_env(c)  # under the lock: on a new board it creates the project registry once
    user, how = pick_slot(agents, live_sessions(folder), holding(p["BOARD_DB"]), cap, want)
    if user is None:
        die("%s is connected already (another session is that agent)" % want_label if how == "busy"
            else "all %d agent slots are in use (MAX_AGENTS)" % cap)
    if not exists(user):
        cmd = shlex.split(c["ADD_AGENT_CMD"]) if c.get("ADD_AGENT_CMD") else \
            ["sh", os.path.join(c["CODE"], "setup", "setup.sh"), "add-agent", user, "--yes"]
        if subprocess.call(cmd + ([user] if c.get("ADD_AGENT_CMD") else []), stdout=sys.stderr) != 0:
            die("could not create %s" % user)
        how = "new"
    with open(os.path.join(folder, user), "w") as f:
        f.write(str(os.getpid()))  # exec keeps this pid: the lease lives exactly as long as the session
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
    os.execv("/usr/bin/setpriv", ["setpriv", "--reuid", user, "--regid", str(pw.pw_gid), "--init-groups",
                                  "--reset-env", "--", "/usr/bin/env", "LANG=C.UTF-8",
                                  "DMAOS_PROJECT=" + p["PROJECT"],
                                  "DMAOS_BOARD_CMD=" + c.get("BOARD_CMD", "/usr/local/bin/board"),
                                  sys.executable, c.get("MCP_SERVER", "/usr/local/lib/dmaos/mcp_server.py")])


if __name__ == "__main__":
    main(sys.argv[1:])
