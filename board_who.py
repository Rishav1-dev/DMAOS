"""board_who - who is acting: identity (who(), owner-only commands and flags), sibling and solo agents, the running
command's flags, and small helpers every part uses.
MIT License (see LICENSE).
"""

import board_git as gitmod
import board_plan as plan
import board_project as project
import contextlib
import io
import os
import re
import sqlite3
import sys
import time

core = None      # the running board module (board.py), set by board_v3.connect
extra = None     # board_extra
identity = None  # board_identity


CAP = 5
COMPACT = os.environ.get("BOARD_VERBOSE") != "1"
IMPLICIT = [False]    # True when the agent did not type --as (identity came from the environment)
FULL_STATUS = [False]
WAITING = [False]   # a --wait command is running: it waits by itself afterwards
NO_PINGS = {"review-status", "review-shell"}  # the MCP server's own calls: news waits for the agent's next board call
CMD = [""]          # the command running now (set by who())


def claim_unit(con):
    """module | task: what one claim takes. module unless the owner says otherwise (2026-12-20; before: task)."""
    return setting(con, "claim_unit", os.environ.get("BOARD_CLAIM_UNIT", "module"))


def keep_claims(con):
    """Once per board: one that already has tasks keeps the task claims it was started with, so an update never changes
    how a running project works."""
    if setting(con, "claim_default", ""):
        return
    if con.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() and "BOARD_CLAIM_UNIT" not in os.environ:
        con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('claim_unit', 'task')")
    con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('claim_default', 'module')")


def migrate(con):
    identity.migrate(con)
    con.executescript("""
CREATE TABLE IF NOT EXISTS modules(name TEXT PRIMARY KEY, paths TEXT DEFAULT '[]', created REAL);
CREATE TABLE IF NOT EXISTS agent_modules(agent TEXT PRIMARY KEY, module TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS checks(task TEXT, n INTEGER, text TEXT, cmd TEXT DEFAULT '', approved INTEGER DEFAULT 0,
    drafted_by TEXT, approved_by TEXT, PRIMARY KEY(task, n));
CREATE TABLE IF NOT EXISTS check_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT, n INTEGER, ts REAL, rc INTEGER,
    secs REAL, excerpt TEXT, file TEXT, line INTEGER, by_agent TEXT);
CREATE TABLE IF NOT EXISTS review_copies(name TEXT PRIMARY KEY, ids TEXT, reviewer TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS failures(id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT, n INTEGER, file TEXT, line INTEGER,
    excerpt TEXT, by_agent TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS disputes(id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT, n INTEGER, by_agent TEXT,
    reason TEXT, ts REAL, closed REAL);
""")
    keep_claims(con)
    have = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    plan.migrate(con)
    project.migrate(con)
    gitmod.migrate(con)
    for col, ddl in (("module", "TEXT"), ("brief", "TEXT DEFAULT ''"), ("ctx", "TEXT DEFAULT '[]'"), ("fix_by", "TEXT"),
                     ("size", "TEXT"), ("spec", "TEXT DEFAULT ''")):
        if col not in have:
            try:
                con.execute("ALTER TABLE tasks ADD COLUMN %s %s" % (col, ddl))
            except sqlite3.OperationalError:
                pass  # another process added it a moment ago
    import board_again
    import board_early
    board_early.migrate(con)
    board_again.migrate(con)


def trunc(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "\u2026"


# ============================================================== step 2: identity

HARDENED = os.environ.get("BOARD_HARDENED") == "1"
SUB_LABEL = re.compile(r"^\.[1-9][0-9]?$")


def who(a):
    """THE place that answers 'who is calling'.
    Cooperative mode: the label given with --as (or BOARD_AGENT); nothing is verified.
    Enforced identity (R6, BOARD_HARDENED=1, set only by the root board service): see verified_who()."""
    CMD[0] = getattr(a, "cmd", "") or ""
    me = a.agent.strip() if getattr(a, "agent", None) else None
    if me:
        me = "owner" if me.lower() == "owner" else me.upper()
    if not HARDENED:
        return me
    return verified_who(me, getattr(a, "cmd", "") or "")


def deny(why):
    print("REFUSED: %s" % why)
    sys.exit(1)


def verified_who(label, cmd):
    """The root service (boardd.py) puts two things in this process's environment, which agents cannot read or set:
    BOARD_PEER_USER, the caller's OS user as the kernel reported it on the socket, and BOARD_PRESENTED_ID, the ID it
    took for that user from its root-only store (agents never see or type it; the owner's credential is typed by the
    owner in the Exec tab). Both must match one stored identity. --as is only needed for a sub-agent label (A1.1,
    same family, same OS user) or by root to act as the owner."""
    peer = os.environ.get("BOARD_PEER_USER", "")
    presented = os.environ.pop("BOARD_PRESENTED_ID", "")  # popped: it never reaches a check or child process
    if not peer:
        deny("the board service did not say who is calling; run board through /usr/local/bin/board")
    con = core.connect()
    try:
        identity.migrate(con)
        if peer == "root":
            if label is None:
                return None  # read-only commands work without identity
            if label != "owner":
                deny("root acts only as the owner (--as owner)")
            if not presented:
                deny("owner commands need the owner credential (typed in the Exec tab, never stored)")
            name, why = identity.verify(con, presented, os_user=None, cmd=cmd, strict=True)
            if name != "owner":
                deny("owner credential not accepted (%s)" % (why or "that ID is not the owner's"))
            return "owner"
        if not presented:
            identity.record_failure(con, peer, "?", cmd, "no ID on file for this OS user")
            deny("OS user %s is not enrolled; the owner runs: setup.sh add-agent %s" % (peer, peer))
        name, why = identity.verify(con, presented, os_user=peer, cmd=cmd, strict=True)
        if not name or name == "owner":
            deny("identity check failed (%s); the owner has been told" % (why or "owner credential from an agent"))
        if label and label != name and not (label.startswith(name) and SUB_LABEL.match(label[len(name):])):
            identity.record_failure(con, peer, name[-2:], cmd, "tried to act as %s" % label[:12])
            deny("you are %s; you may act as %s or a sub-agent label like %s.1" % (name, name, name))
        return label or name
    finally:
        con.close()


def family(name):
    """A1, A1.1 and A1.2 are one family (sub-agents share the parent's OS user)."""
    return (name or "").split(".")[0]


_SOLO = []


def solo():
    """True when only one agent family exists, so a family could never get its modules reviewed. Owner's policy
    (2026-11-26): then a sibling may review, with a warning that is recorded."""
    if not _SOLO:
        con = core.connect()
        try:
            identity.migrate(con)
            rows = identity.people(con).execute("SELECT name FROM identities WHERE name != 'owner'").fetchall()
            if not rows:
                rows = con.execute("SELECT name FROM agents WHERE name != 'owner'").fetchall()
            _SOLO.append(len({family(r["name"]) for r in rows}) <= 1)
        finally:
            con.close()
    return _SOLO[0]


def family_blocks(author, me):
    """True when me may not review author's work: same family, more than one family exists, and another family
    is here (while none is, a sub-agent may review, so the only agent here is not stuck; owner 2026-12-04)."""
    return author != me and family(author) == family(me) and not solo() and not alone_now(me)


def others_here(con, me, seen=None):
    """(agents of other families that are here, every agent of another family the board knows)."""
    seen = core.seen_map(con) if seen is None else seen
    others = sorted(n for n in (set(seen) | set(plan.team(con))) - {"owner"} if family(n) != family(me))
    return [n for n in others if alive(con, n, seen)], others


_ALONE = {}


def alone_now(me):
    """True when other agent families exist but none of them is here (not seen for INACTIVE_MINUTES)."""
    f = family(me)
    hit = _ALONE.get(f)
    if hit and time.time() - hit[0] < 5:
        return hit[1]
    con = core.connect()
    try:
        here, others = others_here(con, me)
    finally:
        con.close()
    _ALONE[f] = (time.time(), bool(others) and not here)
    return _ALONE[f][1]


def alone_hint(con, me):
    """What the only agent here must do so it is not stuck, or None: its work waiting for a review (a sub-agent may
    review it now) and work dealt to agents who are away."""
    if not me or me == "owner":
        return None
    here, others = others_here(con, me)
    if here or not others:
        return None
    tasks = core.all_tasks(con)
    lines = []
    waiting = [t for t in core.sorted_tasks(tasks) if t["status"] == "review" and family(t["owner"] or "") == family(me)]
    for key in sorted({t["module"] or t["id"] for t in waiting}):
        ids = [t["id"] for t in waiting if (t["module"] or t["id"]) == key]
        lines.append("  - your %s waits for a review: have a sub-agent review it: board test %s --as %s.1 "
                     "(allowed while you are the only agent here; recorded)" % (
                         ("module %s (%s)" % (key, ", ".join(ids))) if key not in ids else key, key, family(me)))
    team = plan.team(con)
    for ag in others:
        mod = agent_module(con, ag)
        ids = [t["id"] for t in core.sorted_tasks(tasks) if mod and t["module"] == mod and t["status"] in ("todo", "incomplete")]
        if ids:
            lines.append("  - %s's work (%s) waits for %s: tell the owner one line if it should come to you" % (
                ag, ", ".join(ids), ag))
    if not lines:
        return None
    shown = [n for n in others if n in team] or others
    return "ONLY YOU ARE HERE: you are the only active agent (%s away). Otherwise you will be stuck:\n%s" % (
        ", ".join(shown), "\n".join(lines))


def warn_sibling(con, me, author, what):
    if author != me and family(author) == family(me):
        print("WARNING: %s reviews %s by %s, its own family (%s; recorded)" % (
            me, what, author, "allowed only because one family exists" if solo()
            else "allowed because no other agent is here"))
        with core.tx(con):
            core.add_event(con, me, "sibling_review", "", target=what, author=author)


def explicit_as():
    return any(x == "--as" or x.startswith("--as=") for x in sys.argv[1:])


def require_owner(me, what):
    if me != "owner":
        raise core.Refuse("%s is owner-only: the owner runs it with --as owner" % what)


def guard_owner_flags(orig, flags):
    def run(con, a, me):
        for f in flags:
            if getattr(a, f, False) and me != "owner":
                raise core.Refuse("--%s is owner-only: the owner runs it with --as owner" % f.replace("_", "-"))
        orig(con, a, me)
    return run


# ============================================================== step 5: modules and one-ping offers

def setting(con, key, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def agent_module(con, me):
    r = con.execute("SELECT module FROM agent_modules WHERE agent=?", (me,)).fetchone()
    return r["module"] if r else None


def alive(con, name, seen=None):
    seen = seen if seen is not None else core.seen_map(con)
    return time.time() - (seen.get(name) or 0) <= extra.INACTIVE_MINUTES * 60


def quiet(fn, *args):
    """Run a core command and keep its printout: module-wide commands print one summary instead."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args)
    return buf.getvalue()
