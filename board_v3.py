"""board_v3 - identity function, compact output, signed backup, task briefs, modules and offers, acceptance checks.
MIT License (see LICENSE).

Parts:
  step 2  who() / require_owner(): every identity question goes through one function, so the enforced-identity step
          only has to change who(); owner-only flags; the ID library lives in board_identity.py; signed state backup
  step 3  task briefs (`board brief`, `board edit`)
  step 4  compact output (one table of rewrite rules; BOARD_VERBOSE=1 switches it off)
  step 5  modules, one-ping offers, failed modules go back to their author
  step 6  acceptance checks, `board verify`, failure routing
"""
import argparse
import board_git as gitmod
import board_switch as switch
import board_plan as plan
import board_project as project
import board_help as helpmod
import contextlib
import io
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time

core = None      # the running board module (board.py)
extra = None     # board_extra
identity = None  # board_identity

CAP = 5
COMPACT = os.environ.get("BOARD_VERBOSE") != "1"
IMPLICIT = [False]    # True when the agent did not type --as (identity came from the environment)
FULL_STATUS = [False]
WAITING = [False]   # a --wait command is running: it waits by itself afterwards
NO_PINGS = {"review-status", "review-shell"}  # the MCP server's own calls: news waits for the agent's next board call
CMD = [""]          # the command running now (set by who())
ORIG = {}             # functions of the core that this module wraps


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
    have = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    plan.migrate(con)
    project.migrate(con)
    gitmod.migrate(con)
    for col, ddl in (("module", "TEXT"), ("brief", "TEXT DEFAULT ''"), ("ctx", "TEXT DEFAULT '[]'"), ("fix_by", "TEXT"),
                     ("size", "TEXT")):
        if col not in have:
            try:
                con.execute("ALTER TABLE tasks ADD COLUMN %s %s" % (col, ddl))
            except sqlite3.OperationalError:
                pass  # another process added it a moment ago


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
            rows = con.execute("SELECT name FROM identities WHERE name != 'owner'").fetchall()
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


# ------------------------------------------------------ signed state backup

def _key_path():
    return os.path.join(os.path.dirname(core.DB_PATH), "state.key")


def _key():
    p = _key_path()
    for _ in range(2):
        try:
            with open(p, "rb") as f:
                return f.read().strip()
        except OSError:
            pass
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_hex(32).encode())
        except FileExistsError:
            pass
    raise RuntimeError("cannot create the signing key")


def _sign(body):
    return hmac.new(_key(), json.dumps(body, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def check_state(data):
    """(ok, why). A backup is trusted only if its signature matches: a file in the project folder can be edited by
    anyone who can write there, the signing key lives next to the database where agents cannot."""
    sig = data.get("sig")
    if not sig:
        return False, "not signed"
    if not os.path.exists(_key_path()):
        return False, "no signing key on this machine"
    body = {k: v for k, v in data.items() if k != "sig"}
    if hmac.compare_digest(str(sig), _sign(body)):
        return True, ""
    return False, "the signature does not match: the file was changed"


def backup_path():
    # one trusted copy per database file (several databases may share a folder, as in the tests)
    return os.path.join(os.path.dirname(core.DB_PATH), "backup", os.path.basename(core.DB_PATH) + ".state.json")


def load_state(path):
    """Used by restore(): the trusted copy next to the database first, then the project copy; both must verify."""
    for p in (backup_path(), path):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        ok, why = check_state(data)
        if ok:
            return data
        sys.stderr.write("board: not restoring from %s (%s). The owner can accept an unsigned file once with "
                         "BOARD_ACCEPT_UNSIGNED=1.\n" % (p, why))
        if os.environ.get("BOARD_ACCEPT_UNSIGNED") == "1" and why in ("not signed", "no signing key on this machine"):
            return data
    return None


def export_backup(con):
    p = backup_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    core.write_atomic(p, json.dumps(core.dump_state(con), indent=1))


# ============================================================== step 4: compact output

def _R(pattern, repl):
    return re.compile(pattern), repl


# Phrases cut out of any line (they only repeat what the agent already knows).
SUBS = [
    _R(r" --as owner\b", " --owner"),  # the owner's one flag (--as owner still works)
    _R(r" It is taken - do not start it\.", ""),
    _R(r" Nothing else is free right now\.", ""),
    _R(r" The other agents? hears? about it on their next board command\.", ""),
]
# Whole-line rewrites. A replacement of None drops the line.
RULES = [
    _R(r"^== NEW SINCE YOUR LAST CHECK ==$", "NEWS:"),
    _R(r"^  \[\d\d:\d\d\] (.*)$", r"  \1"),
    _R(r"^  The other agents? hears? about it on their next board command\.$", None),
    _R(r"^  You are free now: board next.*$", None),
    _R(r"^  Next: board next --as \S+$", None),
    _R(r'^CLAIMED (T[A-Z]*\d+) "(.*)" for \S+\.$', r'Claimed \1 "\2".'),
    _R(r"^  Files held by you: (.*)$", r"  Files: \1"),
    _R(r"^  Waiting for you: (.*)$", r"  Unblocks: \1"),
    _R(r"^  When finished: board done (T[A-Z]*\d+) .*$", r'  Finish: board submit \1 --how "..." --result "..."'),
    _R(r"^SUBMITTED (T[A-Z]*\d+) \(.*\) for testing\.\s*$", r"Submitted \1 for testing."),
    _R(r"^  Do not edit these files while they are being tested: (.*)$", r"  Hands off until the verdict: \1"),
    _R(r"^  Their result note: (.*)$", r"  Result: \1"),
    _R(r"^  How to test: (.*)$", r"  How: \1"),
    _R(r"^  Read and run only\. Do NOT edit these files\.$", "  Read and run only; do not edit."),
    _R(r'^  Then:  board pass (T[A-Z]*\d+) --as \S+\s+or\s+board fail \S+ --as \S+ --reason .*$',
       r'  Then: board pass \1  or  board fail \1 --reason "..."'),
    _R(r"^FAILED (T[A-Z]*\d+)\. It is back in the queue.*$", r"Failed \1: back to its author with your reason."),
    _R(r"^LOCKED '(\w+)' for \S+ \((.*?)\)\..*$", r"Locked \1 (\2)."),
    _R(r"^READY FOR YOU, best first.*$", "READY (best first):"),
    _R(r"^Take one:  board claim (T[A-Z]*\d+) --as \S+\s+\(or just:.*$", r"Take one: board claim \1"),
    _R(r"^alive: \S+\. Board commands and file changes both count.*$", "alive (a task is reopened after quiet minutes)"),
    _R(r'^REFUSED: (T[A-Z]*\d+) must be tested by the other agent before it is pushed: .*$',
       r'REFUSED: \1 needs another agent\'s test first: board submit \1 --how "..." --result "..."   (no files held: board done \1 --no-review)'),
]


def apply_rules(line):
    for rx, rep in SUBS:
        line = rx.sub(rep, line)
    for rx, rep in RULES:
        if rx.match(line):
            return None if rep is None else rx.sub(rep, line)
    if IMPLICIT[0] and "board " in line:
        line = re.sub(r" --as (?!owner\b)[A-Za-z0-9.]+", "", line)  # what the OWNER must type keeps --as owner
    return line


class Filter:
    """Rewrites board output line by line so agents read fewer characters. Counts happen after it."""

    def __init__(self, stream):
        self.stream, self.buf, self.blank = stream, "", True

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self._emit(line)
        return len(s)

    def _emit(self, line):
        out = apply_rules(line)
        if out is None:
            return
        if not out.strip():
            if self.blank:
                return
            self.blank = True
        else:
            self.blank = False
        self.stream.write(out + "\n")

    def flush(self):
        if self.buf:
            rest, self.buf = self.buf, ""
            self._emit(rest)
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def install_filter():
    if not COMPACT or (len(sys.argv) > 1 and sys.argv[1] in ("watch", "serve", "guard-commit", "admin")):
        return
    if "--json" in sys.argv:
        return
    IMPLICIT[0] = (bool(os.environ.get("BOARD_AGENT")) or HARDENED) and not explicit_as()
    sys.stdout = Filter(sys.stdout)


def short_ago(ts):
    if not ts:
        return ""
    s = int(time.time() - ts)
    return "now" if s < 60 else "%dm" % (s // 60) if s < 3600 else "%dh" % (s // 3600) if s < 86400 else "%dd" % (s // 86400)


def holder_text(t, seen):
    st = t["status"]
    if st == "claimed":
        last = max(seen.get(t["owner"]) or 0, t["claimed_at"] or 0)
        quiet = " QUIET %s" % short_ago(last) if time.time() - last > core.SILENT_MINUTES * 60 else ""
        return " (%s %s%s)" % (t["owner"], short_ago(t["claimed_at"]), quiet)
    if st == "review":
        return " (%s wrote it; waits for a test)" % t["owner"]
    if st == "testing":
        return " (%s tests it)" % t["reviewer"]
    if st == "passed":
        return " (%s must push)" % t["reviewer"]
    if st == "incomplete":
        return " (left by %s)" % (t["prev_owner"] or "?")
    return ""


def render_status_compact(con):
    tasks = core.all_tasks(con)
    if not tasks or FULL_STATUS[0]:
        return render_status_full(con)
    seen = core.seen_map(con)
    counts = {}
    for t in tasks.values():
        s = core.state_of(t, tasks)
        counts[s] = counts.get(s, 0) + 1
    states = [s for s in core.RANK if counts.get(s) and s != "DONE"]
    lines = ["BOARD %s | %s" % (core.clock(time.time()), ", ".join("%d %s" % (counts[s], s.lower()) for s in states) or "all done")]
    live = [t for t in core.sorted_tasks(tasks) if t["status"] != "done"]
    for t in live[:14]:
        un = core.unmet(t, tasks)
        lines.append('%s %s%s%s "%s"' % (t["id"], core.state_of(t, tasks), holder_text(t, seen),
                                         (" needs " + ",".join(un)) if un else "", trunc(t["title"], 34)))
    if len(live) > 14:
        lines.append("+%d more (board status --full)" % (len(live) - 14))
    if counts.get("DONE"):
        lines.append("+%d done" % counts["DONE"])
    locks = core.live_locks(con)
    if locks:
        lines.append("LOCKS: " + ", ".join("%s->%s" % (l["name"], l["holder"]) for l in locks))
    tags = agent_tags(con, tasks, seen)
    if len(tags) > 1:
        lines.append("AGENTS: " + ", ".join("%s (%s)" % (n, s) for n, s, _ in tags))
    return "\n".join(lines)


def render_status_full(con):
    """The full status, with each agent tagged active, idle or away."""
    out = ORIG["render_status"](con)
    tags = agent_tags(con)
    line = "AGENTS: " + (", ".join("%s (%s, seen %s)" % (n, s, core.ago(ts) if ts else "never") for n, s, ts in tags)
                         or "none yet")
    return re.sub(r"(?m)^AGENTS: .*$", lambda m: line, out)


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


def offers(con, me):
    """What the agent can do next: (items, total, tasks). Never blocked, claimed or proposed work, and never work
    outside the agent's module (cross-module work only when the owner switched it on and the own module is empty)."""
    tasks = core.all_tasks(con)
    if not me or me == "owner" or core.active_task(tasks, me):
        return [], 0, tasks
    mod = agent_module(con, me)
    seen = core.seen_map(con)

    def mine(t):
        if t["for_agent"]:
            return t["for_agent"] == me  # a split-off piece is reserved for the agent it was given to
        return (not mod) or (t["module"] in (None, "", mod))

    def goes_back(t):  # a failed module returns to its author while the author is around
        return bool(t["fix_by"]) and t["fix_by"] != me and alive(con, t["fix_by"], seen)

    waiting = core.waiting_reviews(tasks, me)
    if waiting:  # tests first, as before: the board refuses new work until they are done
        first = sorted(waiting, key=lambda x: x["stage_at"] or 0)[0]
        return [("test", first)], len(waiting), tasks
    inc = extra.open_tasks(tasks)
    ready = core.pick_ready(tasks)
    items = [("takeover", t) for t in inc if mine(t) and not goes_back(t)]
    items += [("start", t) for t in ready if mine(t) and not goes_back(t)]
    # a failed task back with its author first, then split pieces given to me (their parent waits on them)
    items.sort(key=lambda it: 0 if it[1]["fix_by"] == me else 1 if it[1]["for_agent"] == me else 2)
    if not items and mod and setting(con, "cross_module") == "on":
        items = [("cross", t) for t in inc + ready if not mine(t) and not goes_back(t) and not t["for_agent"]]
    return items[:CAP], len(items), tasks


def fmt_offer(kind, t):
    title = trunc(t["title"], 40)
    if kind == "test" and t["module"]:
        return "review module %s (written by %s): board test %s" % (t["module"], t["owner"], t["module"])
    if kind == "test":
        return 'test %s "%s" by %s' % (t["id"], title, t["owner"])
    if kind == "takeover":
        return 'take over %s "%s" (%s went quiet)' % (t["id"], title, t["prev_owner"] or "?")
    tag = (" [module %s]" % t["module"]) if kind == "cross" else ""
    return 'start %s "%s"%s%s' % (t["id"], title, tag, " (it failed its test: fix it)" if t["fix_by"] else "")


def take(con, me, kind, t):
    if kind == "test" and t["module"]:
        module_test(con, me, t["module"])
    elif kind == "test":
        core.cmd_test(con, argparse.Namespace(id=t["id"], force=False), me)
        review_sheet(con, me, [t["id"]], None)
    elif kind == "start" and t["module"] and t["module"] == agent_module(con, me):
        batch_claim(con, me, t["module"])
    else:
        core.cmd_claim(con, argparse.Namespace(id=t["id"], ignore_files=False), me)
        extra.after_claim(con, me)
        show_brief(con, me, t["id"])


def next_step(con, me, show_none=True, best=True):
    """The board takes the best option itself (never cross-module work) and lists the rest. Nothing: say so once."""
    items, total, tasks = offers(con, me)
    if not me or me == "owner" or core.active_task(tasks, me):
        return
    if not items:
        if show_none and WAITING[0] and any(x["status"] not in ("done", "proposed") for x in tasks.values()):
            pass  # the command goes on waiting by itself (--wait)
        elif show_none and any(x["status"] not in ("done", "proposed") for x in tasks.values()):
            print("NOTHING LEFT FOR YOU right now; other work is still open. Wait for it without polling: board wait")
            hint = alone_hint(con, me)
            if hint:
                print(hint)
        elif show_none and project.owner_pending(con):  # more work is coming: stopping now loses the agent
            print("NOTHING LEFT FOR YOU right now; %s. Wait for it without polling: board wait"
                  % project.owner_pending(con))
        elif show_none:
            print("NOTHING LEFT FOR YOU. Tell the owner one line only (for example: 'T1 done, nothing else is free') and stop.")
        return
    # After finishing something the board takes the best option itself; a plain status check-in only takes the one
    # option there is (several: the agent picks). Cross-module work is never taken automatically.
    pick = next((it for it in items if it[0] != "cross"), None) if (best or len(items) == 1) else None
    if pick and extra.AUTO_NEXT:
        kind, t = pick
        rest = [x for k, x in items if x["id"] != t["id"]]
        try:
            take(con, me, kind, t)
        except core.Refuse as e:
            print("(could not take %s: %s)" % (t["id"], e))
            return
        if kind == "test":
            what = t["module"] or t["id"]
            print("CONTINUE: you are reviewing %s. Do not ask the owner. Judge from the checks and diffs above (do not "
                  "print whole files), then "
                  "board pass %s --close --wait  or  board fail %s%s --reason \"...\" --wait" % (
                      what, what, what, " --tasks T.." if t["module"] else ""))
        elif len(mine_claimed(con, me)) > 1:
            ids = mine_claimed(con, me)
            print("CONTINUE: you have %s of module %s. Do not ask the owner. Write them all, then submit them together: "
                  "board submit %s --wait --result \"one line\" (submit runs every check first; if one fails it says "
                  "which and nothing is submitted)" % (", ".join(ids), t["module"], t["module"]))
        else:
            print("CONTINUE: you are on %s. Do not ask the owner. Work it, then board submit it --wait (submit runs "
                  "every check first; if one fails it says which and nothing is submitted). When you stop, tell the "
                  "owner one line only, for example: 'T1 done'." % t["id"])
        now_tasks = core.all_tasks(con)
        rest = [x for x in rest if now_tasks[x["id"]]["status"] == "todo"]
        if rest:
            print("Also open (the board gives you the next one when you finish): %s%s" % (
                ", ".join(x["id"] for x in rest), (" +%d more" % (total - len(items))) if total > len(items) else ""))
        return
    print("NEXT, pick one (no need to ask the owner):")
    for kind, t in items:
        print("  " + fmt_offer(kind, t))
    if total > len(items):
        print("  +%d more" % (total - len(items)))
    print("Take it: board claim <ID>")


def chain(con, me):
    """Replaces board_extra.chain: runs after submit, done and fail. An agent that finished its round gets the next
    one from the pool here, in the same command."""
    plan.auto_balance(con)
    next_step(con, me)


def wrap_status(orig):
    def run(con, a, me):
        plan.auto_balance(con)
        FULL_STATUS[0] = bool(getattr(a, "full", False))
        if me == "owner":
            for line in gitmod.banner(con):
                print(line)
        orig(con, a, me)
        next_step(con, me, best=False)
        if me == "owner":
            for line in check_alerts(con) + project.owner_footer(con) + gitmod.footer(con):
                print(line)
    return run


def wrap_claim(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        raw = getattr(a, "id", None)
        if raw and core.norm_id(raw) not in tasks and resolve_module(con, raw):
            mod = resolve_module(con, raw)
            if agent_module(con, me) not in (None, mod) and me != "owner":
                raise core.Refuse("module %s is not yours (yours is %s)" % (mod, agent_module(con, me)))
            return batch_claim(con, me, mod)
        mod = agent_module(con, me)
        tid = core.norm_id(a.id) if getattr(a, "id", None) else None
        if tid and tid in tasks:
            t = tasks[tid]
            if t["fix_by"] and t["fix_by"] != me and alive(con, t["fix_by"]):
                raise core.Refuse("%s failed its test and goes back to %s to fix" % (tid, t["fix_by"]))
            if t["for_agent"] and t["for_agent"] != me and me != "owner":
                raise core.Refuse("%s is a split-off part reserved for %s" % (tid, t["for_agent"]))
            if t["module"] == plan.POOL and t["status"] == "todo" and me != "owner":
                raise core.Refuse("%s waits in the pool: the board deals it to the first agent that finishes its "
                                  "round (board wait)" % tid)
            if mod and t["module"] not in (None, "", mod) and t["for_agent"] != me:
                items, _, _ = offers(con, me)
                if not any(k == "cross" and x["id"] == tid for k, x in items):
                    raise core.Refuse("%s belongs to module %s; yours is %s%s" % (
                        tid, t["module"], mod, "" if setting(con, "cross_module") == "on" else " (cross-module work is off)"))
        elif not tid:
            items, _, _ = offers(con, me)
            if items and items[0][0] != "test":
                a.id = items[0][1]["id"]
        if getattr(a, "force", False) and tid in tasks and tasks[tid]["status"] == "claimed" and tasks[tid]["owner"] != me:
            # the owner takes a task over from an agent in one step (owner-only: guarded in register)
            quiet(core.cmd_release, con, argparse.Namespace(id=tid, force=True), me)
            print("TAKEN OVER %s from %s." % (tid, tasks[tid]["owner"]))
        orig(con, a, me)
        mine = core.active_task(core.all_tasks(con), me)
        if mine and mine["status"] == "claimed":
            show_brief(con, me, mine["id"])
    return run


def patch_after_claim():
    orig = extra.after_claim

    def after_claim(con, me):
        orig(con, me)
        mine = core.active_task(core.all_tasks(con), me)
        if mine and mine["fix_by"]:
            with core.tx(con):
                con.execute("UPDATE tasks SET fix_by=NULL WHERE id=?", (mine["id"],))
    extra.after_claim = after_claim


def parse_ctx(spec):
    return [s.strip() for s in (spec or "").split(",") if s.strip()]


def wrap_add(orig):
    def run(con, a, me):
        size = (getattr(a, "size", "") or "").strip().upper() or None
        if size and size not in plan.SIZE_UNITS:
            raise core.Refuse("size is S, M, L or XL (how much code the task needs: S under 50 lines, M 50-150, "
                              "L 150-400, XL more)")
        mod = (a.module or "").strip() or None
        if mod is None and me not in (None, "owner"):
            mod = agent_module(con, me)  # an agent's own proposals stay in its module
        if mod:
            row = con.execute("SELECT paths FROM modules WHERE name=?", (mod,)).fetchone()
            if not row:
                raise core.Refuse("there is no module %s (board module list)" % mod)
            paths = [core.norm_path(p) for p in core.jl(row["paths"])]
            files = [core.norm_path(f) for f in (a.files or "").split(",") if f.strip()]
            outside = [f for f in files if paths and not any(f == p or f.startswith(p + "/") for p in paths)]
            if outside:
                raise core.Refuse("files outside module %s (%s): %s" % (mod, ", ".join(paths), ", ".join(outside)))
        lettered = bool(mod and project.module_number(mod))
        out = quiet(orig, con, a, me) if lettered else None
        if not lettered:
            orig(con, a, me)
        row = con.execute("SELECT id FROM tasks WHERE created_by=? ORDER BY n DESC LIMIT 1", (me,)).fetchone()
        if row:
            tid = row["id"]
            with core.tx(con):
                if lettered:  # a planned module's task is named TA<next>, like the plan's own tasks
                    new = project.next_task_id(con, mod)
                    con.execute("UPDATE tasks SET id=? WHERE id=?", (new, tid))
                    con.execute("UPDATE events SET task=? WHERE task=?", (new, tid))
                    out = re.sub(r"\b%s\b" % re.escape(tid), new, out)
                    tid = new
                con.execute("UPDATE tasks SET module=?, brief=?, ctx=? WHERE id=?",
                            (mod, (a.brief or "")[:2000], json.dumps(parse_ctx(a.ctx)), tid))
                if size:
                    con.execute("UPDATE tasks SET size=? WHERE id=?", (size, tid))
        if out is not None:
            sys.stdout.write(out)
        plan.auto_balance(con)
    return run


def cmd_module(con, a, me):
    act = a.action
    if act == "list":
        has = {}
        for r in con.execute("SELECT agent, module FROM agent_modules ORDER BY agent"):
            has.setdefault(r["module"], []).append(r["agent"])
        rows = con.execute("SELECT name, paths FROM modules ORDER BY name").fetchall()
        for r in rows:
            n = con.execute("SELECT COUNT(*) FROM tasks WHERE module=? AND status != 'done'", (r["name"],)).fetchone()[0]
            print("%s  paths %s  agents %s  open tasks %d" % (r["name"], ",".join(core.jl(r["paths"])) or "-",
                                                             ",".join(has.get(r["name"], [])) or "-", n))
        if not rows:
            print("No modules yet. board module add NAME --paths dir1/,dir2/ --as owner")
        print("cross-module work: %s" % setting(con, "cross_module", "off"))
        return
    require_owner(me, "board module %s" % act)
    first, second = (a.first or "").strip(), (a.second or "").strip()
    with core.tx(con):
        if act == "add":
            if not first:
                raise core.Refuse("usage: board module add NAME --paths dir1/,dir2/")
            paths = [core.norm_path(p) for p in (a.paths or "").split(",") if p.strip()]
            con.execute("INSERT OR REPLACE INTO modules(name, paths, created) VALUES(?,?,?)", (first, json.dumps(paths), time.time()))
            print("module %s: %s" % (first, ", ".join(paths) or "no path limit"))
        elif act == "assign":
            agent = core.norm_id(first)
            if not agent or not con.execute("SELECT 1 FROM modules WHERE name=?", (second,)).fetchone():
                raise core.Refuse("usage: board module assign AGENT MODULE (the module must exist)")
            con.execute("INSERT OR REPLACE INTO agent_modules(agent, module) VALUES(?,?)", (agent, second))
            print("%s works in module %s" % (agent, second))
        elif act == "unassign":
            con.execute("DELETE FROM agent_modules WHERE agent=?", (core.norm_id(first),))
            print("%s has no module now" % core.norm_id(first))
        elif act == "remove":
            if con.execute("SELECT 1 FROM tasks WHERE module=? AND status != 'done'", (first,)).fetchone():
                raise core.Refuse("module %s still has open tasks" % first)
            con.execute("DELETE FROM modules WHERE name=?", (first,))
            con.execute("DELETE FROM agent_modules WHERE module=?", (first,))
            print("module %s removed" % first)


def cmd_setting(con, a, me):
    if a.key == "phase":
        if not a.value:
            print("phase = %s" % project.phase(con))
            return
        require_owner(me, "board setting")
        if a.value not in ("planning", "work"):
            raise core.Refuse("the phase is planning or work")
        project.set_setting(con, "phase", a.value)
        print("phase = %s" % a.value)
        return
    defaults = {"cross_module": "off", "auto_balance": "on", "agents": ""}
    if not a.value:
        print("%s = %s" % (a.key, setting(con, a.key, defaults.get(a.key, "off")) or "(not set)"))
        return
    require_owner(me, "board setting")
    ok = (a.key in ("cross_module", "auto_balance") and a.value in ("on", "off")) or a.key == "agents"
    if not ok:
        raise core.Refuse("settings: cross_module on|off, auto_balance on|off, agents A1,A2,...")
    value = ",".join(core.norm_id(x) for x in a.value.split(",") if x.strip()) if a.key == "agents" else a.value
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (a.key, value))
    print("%s = %s" % (a.key, value))
    if a.key in ("agents", "auto_balance"):
        plan.auto_balance(con)


# ============================================================== step 3: task briefs

def extract(spec, cap=2600):  # (brief limit raised 2026-11-24)
    """Part of a project file named by 'path', 'path#Heading' or 'path:10-40'. Secret-looking files are never shown."""
    spec = spec.strip()
    m = re.match(r"^(.+?):(\d+)-(\d+)$", spec)
    head = None
    if m:
        path, lo, hi = m.group(1), int(m.group(2)), int(m.group(3))
    elif "#" in spec:
        path, head = spec.split("#", 1)
    else:
        path = spec
    p = core.norm_path(path)
    root = os.path.normpath(core.ROOT)
    full = os.path.normpath(os.path.join(root, p))
    if not full.startswith(root + os.sep) or extra.sensitive(p):
        return "(not shown: %s)" % spec
    text, _ = extra.read_text(full)
    if text is None:
        return "(cannot read %s)" % p
    lines = text.split("\n")
    if m:
        sel = lines[max(lo - 1, 0):hi]
    elif head:
        want = head.strip().lower()
        start = next((i for i, l in enumerate(lines) if l.startswith("#") and l.lstrip("# ").strip().lower().startswith(want)), None)
        if start is None:
            return "(heading '%s' not found in %s)" % (head.strip(), p)
        level = len(lines[start]) - len(lines[start].lstrip("#"))
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if lines[j].startswith("#") and len(lines[j]) - len(lines[j].lstrip("#")) <= level:
                end = j
                break
        sel = lines[start:end]
    else:
        sel = lines[:40]
    out = "\n".join(sel).strip()
    return out[:cap] + (" ..." if len(out) > cap else "")


def split_offer(con, t, me, est):
    """For a hard task its agent has just claimed and not started: split it now, while another agent is here.
    Pieces need their own files, so a one-file task is never offered a split."""
    files = core.jl(t["files"])
    if t["status"] != "claimed" or t["owner"] != me or t["split_of"] or len(files) < 2:
        return None
    here = others_here(con, me)[0]
    if not here:
        return None
    for f in files:
        full = os.path.join(core.ROOT, f)
        if os.path.exists(full) and os.path.getmtime(full) > (t["claimed_at"] or 0):
            return None  # already started
    half = (len(files) + 1) // 2
    return ("SPLIT IT? %s is hard (about %d s) and %s %s here. If its files can be written apart, split it now, before "
            "you start: board split %s --piece \"files=%s;provides=...\" --piece \"files=%s;provides=...\" (the first "
            "piece stays yours, the rest go to whoever is free first; a piece that uses another piece's work cannot "
            "go). Otherwise just start." % (t["id"], round(est), ", ".join(here), "is" if len(here) == 1 else "are",
                                           t["id"], ",".join(files[:half]), ",".join(files[half:])))


def cmd_brief(con, a, me):
    tasks = core.all_tasks(con)
    if a.id:
        t = core.need_task(tasks, a.id)
    else:
        t = core.active_task(tasks, me) if me else None
        if not t:
            raise core.Refuse("you have no task: board brief T3")
    out = ['BRIEF %s "%s"%s' % (t["id"], t["title"], ("  module %s" % t["module"]) if t["module"] else "")]
    if t["status"] != "done":
        est, tp = plan.estimate(con, t), plan.three_point(con, t)
        if tp:  # enough of this board's own tasks: the median, and split on the 9-in-10 time
            est = tp[0]
            hard = tp[2] >= plan.SPLIT_MIN
            out.append("effort: about %d s, 9 in 10 within %d s (%s)" % (
                round(est), round(tp[2]), "hard" if hard else "medium" if est >= 60 else "easy"))
        else:
            hard = est >= plan.SPLIT_MIN
            out.append("effort: about %d s (%s)" % (round(est), "hard" if hard else "medium" if est >= 60 else "easy"))
        offer = split_offer(con, t, me, est) if hard else None
        if offer:
            out.append(offer)
    goal = (t["brief"] or t["note"] or "").strip()
    if goal:
        out.append("goal: " + trunc(goal, 700))
    if core.jl(t["files"]):
        out.append("files: " + ", ".join(core.jl(t["files"])))
    for d in core.jl(t["needs"]):
        x = tasks.get(d)
        if not x:
            continue
        if x["status"] == "done":
            fl = core.jl(x["changed"]) or core.jl(x["files"])
            out.append("needs %s: done by %s%s%s" % (d, x["owner"] or "?", ("; " + trunc(x["result"], 160)) if x["result"] else "",
                                                     ("; files " + ", ".join(fl[:4])) if fl else ""))
        else:
            out.append("needs %s: %s" % (d, core.state_of(x, tasks).lower()))
    for r in con.execute("SELECT n, text, cmd, approved FROM checks WHERE task=? ORDER BY n", (t["id"],)):
        out.append("check %d [%s]%s %s" % (r["n"], "auto" if r["cmd"] else "manual", "" if r["approved"] else " DRAFT", trunc(r["text"], 140)))
    last = con.execute("SELECT n, file, line, excerpt FROM failures WHERE task=? ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
    if last:
        out.append("last failure: check %s at %s%s: %s" % (last["n"] or "?", last["file"] or "?",
                                                           (":%d" % last["line"]) if last["line"] else "", trunc(last["excerpt"], 200)))
    for spec in core.jl(t["ctx"]):
        out.append("--- %s" % spec)
        out.append(extract(spec))
    text = "\n".join(out)
    print(text if len(text) <= 5000 else text[:5000] + "\n... (brief capped at 5000 characters)")


def cmd_edit(con, a, me):
    with core.tx(con):
        t = core.need_task(core.all_tasks(con), a.id)
        if t["status"] not in ("todo", "proposed"):
            raise core.Refuse("%s is already %s; its brief can no longer change" % (t["id"], t["status"]))
        if me != "owner" and t["created_by"] != me:
            raise core.Refuse("only the owner or the task's creator edits it")
        sets, args = [], []
        if a.brief is not None:
            sets.append("brief=?")
            args.append(a.brief[:2000])
        if a.ctx is not None:
            sets.append("ctx=?")
            args.append(json.dumps(parse_ctx(a.ctx)))
        if a.module is not None:
            if a.module and not con.execute("SELECT 1 FROM modules WHERE name=?", (a.module,)).fetchone():
                raise core.Refuse("there is no module %s" % a.module)
            sets.append("module=?")
            args.append(a.module or None)
        if not sets:
            raise core.Refuse("nothing to change: use --brief, --ctx or --module")
        con.execute("UPDATE tasks SET %s WHERE id=?" % ",".join(sets), args + [t["id"]])
    print("Updated %s." % t["id"])


# ====================================== step 6: acceptance checks, board-run verification, failure routing

LOC = [
    re.compile(r'File "([^"]+)", line (\d+)'),              # python traceback
    re.compile(r"^\s*([\w./\\-]+\.\w+):(\d+)(?::\d+)?"),    # pytest, eslint, gcc ...
    re.compile(r"([\w./\\-]+\.\w+)\((\d+),\d+\)"),          # tsc
]


def parse_location(text):
    """The last file:line in the output that points at a real file inside the project."""
    root = os.path.normpath(core.ROOT)
    found = (None, None)
    for ln in text.splitlines():
        for rx in LOC:
            for m in rx.finditer(ln):
                path = m.group(1).replace("\\", "/")
                full = os.path.normpath(path if os.path.isabs(path) else os.path.join(root, path))
                if full.startswith(root + os.sep) and os.path.isfile(full):
                    found = (os.path.relpath(full, root).replace(os.sep, "/"), int(m.group(2)))
    return found


def tail_excerpt(text, cap=300):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return " | ".join(lines[-3:])[-cap:]


STUCK_FAILS = int(os.environ.get("BOARD_STUCK_FAILS", "4"))


def first_failed(con, tid):
    """The number of the check that failed in the task's latest run, or None."""
    r = con.execute("SELECT n FROM check_runs WHERE task=? AND rc != 0 ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
    return r["n"] if r else None


def open_disputes(con):
    return con.execute("SELECT d.* FROM disputes d JOIN checks c ON c.task = d.task AND c.n = d.n "
                       "WHERE d.closed IS NULL ORDER BY d.id").fetchall()


def check_alerts(con):
    """For the owner (2026-12-09, bench run 4): checks an agent disputes, and tasks stuck on one check that keeps
    failing (an agent that will not bend its code to a wrong check, and says nothing, stops here)."""
    out, disputed = [], set()
    for d in open_disputes(con):
        disputed.add((d["task"], d["n"]))
        out += ["DISPUTED: %s check %d (%s): %s" % (d["task"], d["n"], d["by_agent"], trunc(d["reason"], 200)),
                "  To fix the check: board check remove %s %d --as owner, then board check add %s \"...\" --cmd \"...\" "
                "--as owner" % (d["task"], d["n"], d["task"]),
                "  To keep it as it is: board check keep %s %d --as owner" % (d["task"], d["n"])]
    for t in core.sorted_tasks(core.all_tasks(con)):
        if t["status"] != "claimed":
            continue
        for c in con.execute("SELECT n FROM checks WHERE task=? AND approved=1 AND cmd != '' ORDER BY n", (t["id"],)):
            if (t["id"], c["n"]) in disputed:
                continue
            runs = con.execute("SELECT rc FROM check_runs WHERE task=? AND n=? AND ts >= ? ORDER BY id DESC LIMIT 50",
                               (t["id"], c["n"], t["claimed_at"] or 0)).fetchall()
            fails = 0
            for r in runs:
                if r["rc"] == 0:
                    break
                fails += 1
            if fails >= STUCK_FAILS:
                out += ["STUCK: %s check %d failed %d times in a row (%s)" % (t["id"], c["n"], fails, t["owner"]),
                        "  To look: board check list %s --as owner. If the check is wrong, replace it (board check "
                        "remove, then board check add)" % t["id"]]
    return out


def dispute_check(con, a, me, tid):
    tasks = core.all_tasks(con)
    t = tasks[tid]
    if not ((t["status"] == "claimed" and t["owner"] == me) or (t["status"] == "testing" and t["reviewer"] == me)):
        raise core.Refuse("only the agent on %s (or its reviewer) disputes its checks" % tid)
    if not a.rest or not a.rest[0].isdigit():
        raise core.Refuse('usage: board check dispute %s N "why the check is wrong"' % tid)
    n, reason = int(a.rest[0]), " ".join(a.rest[1:]).strip()
    if not reason:
        raise core.Refuse('say why check %d is wrong: board check dispute %s %d "why"' % (n, tid, n))
    if not con.execute("SELECT 1 FROM checks WHERE task=? AND n=? AND approved=1", (tid, n)).fetchone():
        raise core.Refuse("%s has no approved check %d (board check list %s)" % (tid, n, tid))
    with core.tx(con):
        con.execute("UPDATE disputes SET closed=? WHERE task=? AND n=? AND closed IS NULL", (time.time(), tid, n))
        con.execute("INSERT INTO disputes(task,n,by_agent,reason,ts) VALUES(?,?,?,?,?)",
                    (tid, n, me, reason[:400], time.time()))
        core.add_event(con, me, "dispute", tid, n=n, reason=reason[:200])
    print("DISPUTED %s check %d. The owner sees it at the top of their status and fixes or keeps the check. Keep your "
          "code to the spec: do not change your code to fit a check you believe is wrong. You hear the decision on "
          "your next board command." % (tid, n))


def keep_check(con, a, me, tid):
    require_owner(me, "keeping a disputed check")
    nums = [int(x) for x in a.rest if x.isdigit()]
    if not nums:
        raise core.Refuse("usage: board check keep %s N --as owner" % tid)
    with core.tx(con):
        for n in nums:
            con.execute("UPDATE disputes SET closed=? WHERE task=? AND n=? AND closed IS NULL", (time.time(), tid, n))
            core.add_event(con, me, "dispute_kept", tid, n=n)
    print("kept checks %s of %s as they are; the dispute is closed and the agent hears it" % (",".join(map(str, nums)), tid))


def cmd_check(con, a, me):
    tid = core.norm_id(a.task)
    core.need_task(core.all_tasks(con), tid)
    if a.action == "dispute":
        return dispute_check(con, a, me, tid)
    if a.action == "keep":
        return keep_check(con, a, me, tid)
    if a.action == "list":
        rows = con.execute("SELECT n, text, cmd, approved FROM checks WHERE task=? ORDER BY n", (tid,)).fetchall()
        if not rows:
            print("No checks for %s." % tid)
        for r in rows:
            print("%d [%s]%s %s%s" % (r["n"], "auto" if r["cmd"] else "manual", "" if r["approved"] else " DRAFT (not approved: never run)",
                                       r["text"], ("   $ " + r["cmd"]) if r["cmd"] else ""))
        return
    if not me:
        raise core.Refuse("say who you are with --as NAME")
    if a.action == "add":
        text = " ".join(a.rest).strip()
        cmdline = (a.check_cmd or "").strip()
        if not text or "\n" in cmdline:
            raise core.Refuse('usage: board check add T1 "what must be true" [--cmd "pytest -q tests/test_x.py"]')
        with core.tx(con):
            n = con.execute("SELECT COALESCE(MAX(n),0)+1 FROM checks WHERE task=?", (tid,)).fetchone()[0]
            ok = 1 if me == "owner" else 0
            con.execute("INSERT INTO checks(task,n,text,cmd,approved,drafted_by,approved_by) VALUES(?,?,?,?,?,?,?)",
                        (tid, n, text[:300], cmdline, ok, me, "owner" if ok else None))
        print("check %d added%s" % (n, "" if ok else " as a DRAFT: it runs only after the owner approves it "
                                                    "(board check approve %s %d --as owner)" % (tid, n)))
    elif a.action == "approve":
        require_owner(me, "approving a check")
        nums = [int(x) for x in a.rest if x.isdigit()]
        if not nums:
            raise core.Refuse("usage: board check approve T1 1 2 --as owner")
        with core.tx(con):
            for n in nums:
                con.execute("UPDATE checks SET approved=1, approved_by=? WHERE task=? AND n=?", (me, tid, n))
        print("approved checks %s of %s" % (",".join(map(str, nums)), tid))
    elif a.action == "remove":
        nums = [int(x) for x in a.rest if x.isdigit()]
        with core.tx(con):
            for n in nums:
                r = con.execute("SELECT approved, drafted_by FROM checks WHERE task=? AND n=?", (tid, n)).fetchone()
                if r and me != "owner" and (r["approved"] or r["drafted_by"] != me):
                    raise core.Refuse("only the owner removes an approved check or someone else's")
                con.execute("DELETE FROM checks WHERE task=? AND n=?", (tid, n))
                con.execute("UPDATE disputes SET closed=? WHERE task=? AND n=? AND closed IS NULL", (time.time(), tid, n))
        print("removed checks %s of %s" % (",".join(map(str, nums)), tid))


def cmd_verify(con, a, me):
    """Runs the owner-approved automatic checks of a task being tested. Only approved commands ever run."""
    tid = core.norm_id(a.id)
    t = core.need_task(core.all_tasks(con), tid)
    if not (me == "owner" or (t["status"] in ("testing", "passed") and t["reviewer"] == me)):
        raise core.Refuse("only the tester of %s (or the owner) runs its checks" % tid)
    source = files = None
    if gitmod.enabled() and t["status"] in ("testing", "passed"):  # rerun the review's own copy, never another one
        key = gitmod.key_for([tid], t["module"])
        man = gitmod.call("held", key=key)["manifest"]
        if man is not None:
            source, files = "held:%s" % key, sorted(man)
    failed, total, lines = run_checks(con, tid, me, a.timeout, source=source, files=files)
    if not total:
        print("No approved automatic checks for %s." % tid)
        return
    for line in lines:
        print(line)
    print("%d of %d automatic checks failed" % (failed, total) if failed else "all automatic checks passed")


def sandbox_run(argv, timeout, run=None):
    """Enforced identity: the board (boardsvc) never runs agent code itself, or that code would hold the board's
    rights. It asks the root service's runner socket, which runs the command as the `sandbox` user with a clean
    environment and a timeout: in a fresh copy of test copy `run` (R7), else in the project folder. -> (rc, output)."""
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout + 30)
    try:
        s.connect(os.environ["BOARD_RUNNER"])
        req = {"argv": argv, "timeout": timeout}
        if run:
            req["run"] = run
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    except OSError as e:
        return 126, "the sandbox runner is not reachable (%s); the owner runs: setup.sh start" % e
    finally:
        s.close()
    try:
        r = json.loads(buf.decode("utf-8", "replace"))
        return int(r["rc"]), str(r.get("out", ""))
    except (ValueError, KeyError, TypeError):
        return 126, "the sandbox runner gave no answer"


def check_files(con, tid):
    """R7: what goes into a task's test copy: main plus its own files (and those of its split parts already
    submitted). No other unmerged work: what a check sees is what is reviewed and merged with it (2026-12-09)."""
    tasks = core.all_tasks(con)
    ids = [tid] + [c for c in plan.children(con, tid) if c in tasks and tasks[c]["status"] in ("review", "testing", "passed")]
    return gitmod.files_for(con, ids)


def run_checks(con, tid, me, timeout=0, source=None, files=None):
    """Run the owner-approved automatic checks of a task; every run is recorded. -> (failed, total, lines).
    R7 (git set up): the checks run in a test copy (main + the files) instead of the shared folder; `source`
    "held:<key>" builds it from the bytes held for review."""
    rows = con.execute("SELECT n, cmd FROM checks WHERE task=? AND approved=1 AND cmd != '' ORDER BY n", (tid,)).fetchall()
    if not rows:
        return 0, 0, []
    run_id = None
    if gitmod.enabled():
        gitmod.ensure_main(con)  # no git: the board's main copy stands in for main
        run_id = gitmod.call("prepare-test", files=check_files(con, tid) if files is None else files,
                             source=source or "shared")["run"]
    try:
        return checks_in(con, tid, me, rows, timeout, run_id)
    finally:
        if run_id:
            gitmod.call("end-test", run=run_id)


def checks_in(con, tid, me, rows, timeout, run_id):
    limit = timeout or float(os.environ.get("BOARD_CHECK_TIMEOUT", "120"))
    failed, lines = 0, []
    for r in rows:
        t0 = time.time()
        try:
            if run_id and gitmod.local():
                wd = gitmod.call("work", run=run_id)["dir"]
                try:
                    p = subprocess.run(shlex.split(r["cmd"]), cwd=wd, capture_output=True, text=True, timeout=limit,
                                       env=dict(os.environ, CI="1"))
                finally:
                    shutil.rmtree(wd, ignore_errors=True)
                rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
            elif os.environ.get("BOARD_RUNNER"):
                rc, out = sandbox_run(shlex.split(r["cmd"]), limit, run=run_id)
            else:
                p = subprocess.run(shlex.split(r["cmd"]), cwd=core.ROOT, capture_output=True, text=True, timeout=limit,
                                   env=dict(os.environ, CI="1"))
                rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            rc, out = 124, "timed out after %d s" % limit
        except FileNotFoundError:
            rc, out = 127, "command not found: %s" % shlex.split(r["cmd"])[0]
        except (OSError, ValueError) as e:
            rc, out = 126, str(e)
        secs = time.time() - t0
        file, line = parse_location(out) if rc else (None, None)
        excerpt = tail_excerpt(out) if rc else ""
        with core.tx(con):
            con.execute("INSERT INTO check_runs(task,n,ts,rc,secs,excerpt,file,line,by_agent) VALUES(?,?,?,?,?,?,?,?,?)",
                        (tid, r["n"], time.time(), rc, secs, excerpt, file, line, me))
        if rc:
            failed += 1
            lines.append("check %d FAIL (exit %d, %.1fs)%s %s" % (
                r["n"], rc, secs, (" at %s%s" % (file, (":%d" % line) if line else "")) if file else "", excerpt))
        else:
            lines.append("check %d PASS (%.1fs)" % (r["n"], secs))
    return failed, len(rows), lines


def wrap_test(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        raw = getattr(a, "id", None)
        tid = core.norm_id(raw) if raw else None
        mine = core.active_task(tasks, me)
        if mine and mine["status"] == "testing" and mine["reviewer"] == me:
            # a review already under way (often started by the board itself after submit or --wait):
            # asking for it again shows it again; asking for anything else says what to finish first
            mod = mine["module"]
            ids = [t["id"] for t in core.sorted_tasks(tasks) if t["status"] == "testing" and t["reviewer"] == me
                   and (t["module"] == mod if mod else t["id"] == mine["id"])]
            what, name = ("module %s" % mod, mod) if mod else (mine["id"], mine["id"])
            if not raw or tid in ids or (mod and resolve_module(con, raw) == mod):
                print("REVIEWING %s (already yours): %s" % (what, ", ".join(ids)))
                review_sheet(con, me, ids, mod)
                return
            raise core.Refuse("you are already reviewing %s (%s): finish it first with board pass %s or board fail %s "
                              "--reason \"...\"" % (what, ", ".join(ids), name, name))
        mod = None
        if tid and tid not in tasks:
            mod = resolve_module(con, raw)
            if not mod:
                core.need_task(tasks, raw)
        elif tid:
            mod = tasks[tid]["module"] if tasks[tid]["status"] == "review" else None
        else:
            waiting = core.waiting_reviews(tasks, me)
            mod = waiting[0]["module"] if waiting else None
        if mod:
            module_test(con, me, mod)
            return
        if tid and tid in tasks and tasks[tid]["status"] == "review":
            author = tasks[tid]["owner"]
            if family_blocks(author, me) and not getattr(a, "force", False):
                raise core.Refuse("%s was written by %s, your own family; another family has to test it" % (tid, author))
        orig(con, a, me)
        t = core.active_task(core.all_tasks(con), me)
        if t and t["status"] == "testing":
            warn_sibling(con, me, t["owner"], t["id"])
            review_sheet(con, me, [t["id"]], None)
    return run


def wrap_pass(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        ids, mod = targets(con, tasks, a.id, me)
        close = bool(getattr(a, "close", False)) or gitmod.enabled()  # with git on, the board pushes: always a close
        if mod is None and not close:  # one task, the original way (push instructions follow)
            t = tasks.get(ids[0])
            if t and t["status"] == "testing" and t["reviewer"] == me:
                probs = pass_problems(con, t, attest_for(getattr(a, "attest", ""), ids)[ids[0]], True)
                if probs:
                    raise core.Refuse(probs[0])
            orig(con, a, me)
            return
        pass_many(con, a, me, ids, mod, close)
    return run


def wrap_fail(orig, modules=True):
    def run(con, a, me):
        tid = core.norm_id(a.id)
        t = core.all_tasks(con).get(tid)
        if modules and not t and resolve_module(con, a.id):
            return fail_module(con, a, me, resolve_module(con, a.id))
        testing = bool(t) and t["status"] == "testing" and t["reviewer"] == me
        if testing:
            gitmod.forget(con, t["module"] or tid)  # R7: never push bytes that failed
        n = int(getattr(a, "check", 0) or 0)
        file = line = None
        excerpt = (getattr(a, "excerpt", "") or "")[:300]
        at = (getattr(a, "at", "") or "").strip()
        if at:
            f, _, ln = at.rpartition(":")
            file, line = (f, int(ln)) if ln.isdigit() and f else (at, None)
        q = ("SELECT * FROM check_runs WHERE task=? AND rc != 0 AND ts>=? " + ("AND n=? " if n else "")
             + "ORDER BY id DESC LIMIT 1")
        since = (t["stage_at"] or 0) if testing else 0
        last = con.execute(q, (tid, since, n) if n else (tid, since)).fetchone()
        if last:
            n, file, line = n or last["n"], file or last["file"], line or last["line"]
            excerpt = excerpt or last["excerpt"] or ""
        if n or file or excerpt:
            parts = ["check %d failed" % n] if n else ["failed"]
            if file:
                parts.append("at %s%s" % (file, (":%d" % line) if line else ""))
            reason = " ".join(parts) + ((": " + excerpt) if excerpt else "")
            if getattr(a, "reason", ""):
                reason += " | " + a.reason
            a.reason = reason[:420]
            with core.tx(con):
                con.execute("INSERT INTO failures(task,n,file,line,excerpt,by_agent,ts) VALUES(?,?,?,?,?,?,?)",
                            (tid, n or None, file, line, excerpt, me, time.time()))
        author, before = (t["owner"] if t else None), (t["fix_by"] if t else None)
        if testing and author:  # set before the chain runs, so the tester is not offered the module it just failed
            with core.tx(con):
                con.execute("UPDATE tasks SET fix_by=? WHERE id=?", (author, tid))
        try:
            orig(con, a, me)
        except core.Refuse:
            if testing and author:
                with core.tx(con):
                    con.execute("UPDATE tasks SET fix_by=? WHERE id=?", (before, tid))
            raise
    return run


# ============================ cheaper flow: fewer turns per task, review once per module (2026-11-24)

DIFF_CAP = int(os.environ.get("BOARD_REVIEW_DIFF_CHARS", "30000"))  # 8000 until bench run 1: full code, capped
FULL_LINES = int(os.environ.get("BOARD_REVIEW_FULL_LINES", "150"))  # a new file up to this many lines is shown whole
WAIT_SECONDS = float(os.environ.get("BOARD_WAIT_SECONDS", "540"))


def quiet(fn, *args):
    """Run a core command and keep its printout: module-wide commands print one summary instead."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args)
    return buf.getvalue()


def show_brief(con, me, tid):
    print()
    cmd_brief(con, argparse.Namespace(id=tid), me)


def resolve_module(con, raw):
    raw = (raw or "").strip().lower()
    for r in con.execute("SELECT name FROM modules"):
        if r["name"].lower() == raw:
            return r["name"]
    return None


def review_ready(tasks, mod):
    """A module goes to review once none of its open tasks is in progress or ready to start (blocked ones do not
    hold it back, so a cross-module dependency cannot deadlock it). One review of a module at a time."""
    group = [t for t in tasks.values() if t["module"] == mod]
    if not any(t["status"] == "review" for t in group) or any(t["status"] == "testing" for t in group):
        return False
    pickable = {t["id"] for t in core.pick_ready(tasks)}
    return not any(t["status"] in ("claimed", "incomplete") or t["id"] in pickable for t in group)


REVIEW_GRACE_SECONDS = float(os.environ.get("BOARD_REVIEW_GRACE_SECONDS", "30"))


def agent_state(con, ag, tasks=None, seen=None):
    """active: on a task or a review; idle: here (seen within INACTIVE_MINUTES) with nothing in hand; away: not seen
    for INACTIVE_MINUTES."""
    tasks = core.all_tasks(con) if tasks is None else tasks
    if not alive(con, ag, seen):
        return "away"
    return "active" if core.active_task(tasks, ag) else "idle"


def agent_tags(con, tasks=None, seen=None):
    tasks = core.all_tasks(con) if tasks is None else tasks
    seen = core.seen_map(con) if seen is None else seen
    names = sorted((set(seen) | set(plan.team(con))) - {"owner"})
    return [(n, agent_state(con, n, tasks, seen), seen.get(n)) for n in names]


def split_authors(tasks, mod):
    """The agents who wrote split work in module mod (a split task and its parts); empty if it holds none."""
    group = [t for t in tasks.values() if t["module"] == mod]
    parents = {t["split_of"] for t in group if t["split_of"]}
    return {t["owner"] for t in group if t["owner"] and (t["id"] in parents or t["split_of"] in parents)}


def author_review(con, tasks, mod, me):
    """Why me, an author of split work in mod, may review the whole module (its own part included), or None.
    One review covers every part, by an agent who wrote none of it while one is here; an author takes it only when
    no such agent is here (away = not seen for INACTIVE_MINUTES), or none took it within REVIEW_GRACE_SECONDS, for
    example because its owner keeps it free (its context is nearly full)."""
    authors = split_authors(tasks, mod)
    if me not in authors:
        return None
    seen = core.seen_map(con)
    others = (set(seen) | set(plan.team(con))) - authors - {"owner"}
    here = sorted(ag for ag in others if not any(family_blocks(a, ag) for a in authors)
                  and agent_state(con, ag, tasks, seen) != "away")
    if not here:
        return "no third agent is here"
    since = max([t["stage_at"] or 0 for t in tasks.values() if t["module"] == mod and t["status"] == "review"] or [0])
    if time.time() - since >= REVIEW_GRACE_SECONDS:
        return "%s did not take it within %d s" % (", ".join(here), REVIEW_GRACE_SECONDS)
    return None


def _author_review(tasks, mod, me):
    con = core.connect()
    try:
        return author_review(con, tasks, mod, me)
    finally:
        con.close()


def patch_flow():
    def waiting_reviews(tasks, me):
        """Reviews me may take, oldest first. A module with split work is reviewed whole: never by one of its authors
        while a third agent could (author_review)."""
        out, why = [], {}
        for t in sorted([t for t in tasks.values() if t["status"] == "review"], key=lambda t: t["stage_at"] or 0):
            if any(x["split_of"] == t["id"] and x["status"] not in ("review", "testing", "passed", "done")
                   for x in tasks.values()):
                continue  # a split parent is reviewed with its pieces, once every piece is submitted
            mod = t["module"]
            if mod and not review_ready(tasks, mod):
                continue
            if mod and me and me in split_authors(tasks, mod):
                if mod not in why:
                    why[mod] = _author_review(tasks, mod, me)
                if why[mod]:
                    out.append(t)
                continue
            if t["owner"] != me and not family_blocks(t["owner"], me):
                out.append(t)
        return out

    core.waiting_reviews = waiting_reviews
    # A need is met only once it is done (merged into main), inside a module too (2026-12-09). The old shortcut let a
    # task build on a sibling still in review, and module rounds then merged it first (bench run 3: main broken).


def attest_for(text, ids):
    """'1,2' (one task) or 'T3:1,T5:2' (a module) -> {task: {numbers}}."""
    out = {i: set() for i in ids}
    for part in [p.strip() for p in (text or "").split(",") if p.strip()]:
        tid, _, n = part.rpartition(":")
        tid = core.norm_id(tid) if tid else (ids[0] if len(ids) == 1 else "")
        if tid in out:
            out[tid].add(n.strip())
    return out


def pass_problems(con, t, attested, single):
    tid = t["id"]
    rows = con.execute("SELECT n, cmd FROM checks WHERE task=? AND approved=1 ORDER BY n", (tid,)).fetchall()
    bad = []
    for r in rows:
        if r["cmd"]:
            last = con.execute("SELECT rc FROM check_runs WHERE task=? AND n=? AND ts>=? ORDER BY id DESC LIMIT 1",
                               (tid, r["n"], t["stage_at"] or 0)).fetchone()
            if not last or last["rc"] != 0:
                bad.append(str(r["n"]))
    out = []
    if bad:
        out.append("checks %s have not passed in a board run: board verify %s" % (",".join(bad), tid) if single else
                   "%s: checks %s have not passed in this review (fail it, or rerun: board verify %s)" % (tid, ",".join(bad), tid))
    miss = sorted({str(r["n"]) for r in rows if not r["cmd"]} - attested, key=int)
    if miss:
        out.append("manual checks %s need your attestation: board pass %s --attest %s" % (",".join(miss), tid, ",".join(miss))
                   if single else "%s: manual checks %s need your attestation: --attest %s" % (
                       tid, ",".join(miss), ",".join("%s:%s" % (tid, m) for m in miss)))
    return out


def targets(con, tasks, raw, me):
    tid = core.norm_id(raw)
    if tid in tasks:
        return [tid], None
    mod = resolve_module(con, raw)
    if not mod:
        core.need_task(tasks, raw)
    ids = [t["id"] for t in core.sorted_tasks(tasks) if t["module"] == mod and t["status"] == "testing" and t["reviewer"] == me]
    if not ids:
        raise core.Refuse("nothing of module %s is under your review (start it with: board test %s)" % (mod, mod))
    return ids, mod


def module_test(con, me, mod):
    with core.tx(con):
        tasks = core.all_tasks(con)
        mine = core.active_task(tasks, me)
        if mine:
            raise core.Refuse("you are still on %s. Finish it first, then review." % mine["id"])
        if not review_ready(tasks, mod):
            open_ = [t["id"] for t in core.sorted_tasks(tasks) if t["module"] == mod and t["status"] in ("todo", "claimed", "incomplete")]
            raise core.Refuse("module %s is not ready for review yet%s" % (mod, (": still open " + ", ".join(open_)) if open_ else ""))
        why = None
        if me in split_authors(tasks, mod):
            why = author_review(con, tasks, mod, me)
            if not why:
                raise core.Refuse("module %s holds split work you wrote part of: an agent who wrote none of it reviews "
                                  "all of it. If nobody takes it within %d s, an author may: board wait"
                                  % (mod, REVIEW_GRACE_SECONDS))
        group = [t for t in core.sorted_tasks(tasks) if t["module"] == mod and t["status"] == "review"
                 and (why or (t["owner"] != me and not family_blocks(t["owner"], me)))]
        if not group:
            raise core.Refuse("nothing in module %s waits for your review (nobody reviews their own or their family's "
                              "tasks)" % mod)
        now = time.time()
        for t in group:
            con.execute("UPDATE tasks SET status='testing', reviewer=?, stage_at=? WHERE id=?", (me, now, t["id"]))
            core.add_event(con, me, "test", t["id"], module=mod)
        if why:
            core.add_event(con, me, "author_review", "", module=mod, why=why,
                           own=[t["id"] for t in group if t["owner"] == me])
    ids = [t["id"] for t in group]
    if why:
        print("WARNING: %s reviews module %s including its own work (%s), because %s (recorded)" % (
            me, mod, ", ".join(t["id"] for t in group if t["owner"] == me), why))
    for author in sorted({t["owner"] for t in group} - {me}):
        warn_sibling(con, me, author, "module " + mod)
    core.say("%s is REVIEWING module %s (%s)" % (me, mod, ", ".join(ids)))
    print("REVIEWING module %s: %s, written by %s. Read and run only; do not edit." % (
        mod, ", ".join(ids), ", ".join(sorted({t["owner"] for t in group}))))
    review_sheet(con, me, ids, mod)
    return ids


def send_back_drifted(con, me, ids, mod, key, bad):
    """The held bytes are not the submitted bytes: back to the author, naming the paths; nothing is tested."""
    gitmod.forget(con, key)
    owners = sorted({core.all_tasks(con)[t]["owner"] or "" for t in ids} - {""})
    reason = ("files changed after the submit (the reviewed diff is not what is on disk): %s. Do not edit files "
              "after board submit; fix the work and submit again" % ", ".join(bad[:10]))[:420]
    one = wrap_fail(core.cmd_fail, modules=False)
    for tid in ids:
        quiet(one, con, argparse.Namespace(id=tid, reason=reason, force=False, note="", check=0, at="", excerpt=""), me)
    raise core.Refuse("review stopped: %s. %s %s back to %s." % (
        reason.split(". ")[0], ", ".join(ids), "is" if len(ids) == 1 else "are", ", ".join(owners) or "the author"))


def diff_shares(sizes, cap):
    """Split the review's diff budget fairly: small diffs are shown whole, the rest share what is left evenly, so
    one big file never hides the others. -> characters to show per entry (0 = nothing to show)."""
    out, left = [0] * len(sizes), cap
    todo = sorted((s, i) for i, s in enumerate(sizes) if s)
    for k, (s, i) in enumerate(todo):
        out[i] = min(s, left // (len(todo) - k))
        left -= out[i]
    return out


OUTLINE_MAX = 40  # outline lines per new file
_DECL = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?\s+\w+|class\s+\w+)|"
                   r"^\s*(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|\w+\s*=>)|"
                   r"^\s*(?:\w+\s*\(\)\s*\{|function\s+\w+)")


def added_text(diff):
    """The content of a new file, from its stored diff (every line after the header is a + line)."""
    return "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))


def _doc1(node):
    import ast
    d = ast.get_docstring(node) or ""
    return d.strip().splitlines()[0][:80] if d.strip() else ""


def outline(path, text):
    """What a new file declares, one line each ("L12  def name(args): first docstring line"): the summary a reviewer
    reads instead of the file. None when nothing can be outlined (the sheet then shows the start of the diff)."""
    lines = []
    if path.endswith(".py"):
        import ast
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            tree = None
        if tree is not None:
            if _doc1(tree):
                lines.append((1, '"""%s"""' % _doc1(tree)))

            def walk(body, pad):
                for n in body:
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        if isinstance(n, ast.ClassDef):
                            head = "class %s%s:" % (n.name, "(%s)" % ", ".join(ast.unparse(b) for b in n.bases)
                                                    if n.bases else "")
                        else:
                            head = "%sdef %s(%s):" % ("async " if isinstance(n, ast.AsyncFunctionDef) else "", n.name,
                                                      ast.unparse(n.args))
                        lines.append((n.lineno, pad + head + ("  " + _doc1(n) if _doc1(n) else "")))
                        if isinstance(n, ast.ClassDef):
                            walk(n.body, pad + "  ")
            walk(tree.body, "")
    else:
        for i, l in enumerate(text.splitlines(), 1):
            if _DECL.match(l):
                lines.append((i, l.strip().rstrip("{").strip()[:120]))
    if not lines:
        return None
    out = ["L%-4d %s" % (n, s) for n, s in lines[:OUTLINE_MAX]]
    if len(lines) > OUTLINE_MAX:
        out.append("... %d more declarations" % (len(lines) - OUTLINE_MAX))
    return out


def review_sheet(con, me, ids, mod):
    """Everything a reviewer needs in one printout: goals, the checks (run by the board now) and the stored diff."""
    tasks = core.all_tasks(con)
    failed_any, attest = 0, []
    held = None
    if gitmod.enabled():  # R7: what is reviewed and tested is held, byte for byte, until it is pushed or failed
        key = gitmod.key_for(ids, mod)
        hold_ids = [t["id"] for t in core.sorted_tasks(tasks) if t["module"] == mod and t["status"] in ("testing", "passed")] \
            if mod else ids
        man = gitmod.ensure_held(con, key, hold_ids)["files"]
        held = (key, sorted(man))
        bad = gitmod.drift(con, hold_ids, man)
        if bad:  # the author edited after submitting: the stored diff is not what would be tested and pushed
            send_back_drifted(con, me, ids, mod, key, bad)
    for tid in ids:
        t = tasks[tid]
        if mod:
            print('--- %s "%s" by %s' % (tid, trunc(t["title"], 50), t["owner"]))
            goal = (t["brief"] or t["note"] or "").strip()
            if goal:
                print("  Goal: " + trunc(goal, 200))
            if t["result"]:
                print("  Result: " + trunc(t["result"], 160))
        rows = con.execute("SELECT n, text, cmd, approved FROM checks WHERE task=? ORDER BY n", (tid,)).fetchall()
        for r in rows:
            if r["approved"]:
                print("  %d [%s] %s" % (r["n"], "auto" if r["cmd"] else "manual", trunc(r["text"], 120)))
        drafts = sum(1 for r in rows if not r["approved"])
        if drafts:
            print("  (%d draft check%s not approved: ignored)" % (drafts, "" if drafts == 1 else "s"))
        failed, total, lines = run_checks(con, tid, me, source="held:%s" % held[0] if held else None,
                                          files=held[1] if held else None)
        failed_any += failed
        for line in lines:
            print("  " + line)
        manual = [str(r["n"]) for r in rows if r["approved"] and not r["cmd"]]
        attest += ["%s:%s" % (tid, m) for m in manual] if mod else manual
    if not gitmod.enabled():  # bench run 1: nothing said the checks ran on the shared folder, not on main + the files
        print("  No merge test: git is not set up, so the checks ran on the shared folder, not on main plus these "
              "files (the owner: board git setup --owner).")
    print("  Changes:")
    entries = [(tid, r) for tid in ids for r in con.execute(
        "SELECT path, kind, added, removed, diff FROM diffs WHERE task=? AND path != '' ORDER BY path", (tid,))]
    # A new file up to FULL_LINES lines is shown whole (bench run 1: outlines let reviews pass without reading code);
    # only longer new files get the outline.
    outlines = [outline(r["path"], added_text(r["diff"] or "")) if r["kind"] == "added" and r["diff"]
                and added_text(r["diff"]).count("\n") + 1 > FULL_LINES else None for _, r in entries]
    shares = diff_shares([len(r["diff"] or "") if r["kind"] in ("added", "modified", "deleted") and not o else 0
                          for (_, r), o in zip(entries, outlines)], DIFF_CAP)
    cut = False
    for (tid, r), n, o in zip(entries, shares, outlines):
        print("  %s %s %s +%d -%d" % (tid, r["kind"], r["path"], r["added"], r["removed"]))
        if o:  # a new file: its outline is the summary; the whole file is one command away
            cut = True
            print("    outline (full code: board diff %s %s):" % (tid, r["path"]))
            for line in o:
                print("    " + line)
            continue
        text = (r["diff"] or "").rstrip("\n")
        if not n or not text:
            continue
        shown = text if n >= len(text) else text[:n].rsplit("\n", 1)[0]
        print(shown)
        if len(shown) < len(text):
            cut = True
            print("  ... %d more lines: board diff %s %s" % (text[len(shown):].strip("\n").count("\n") + 1, tid, r["path"]))
    if cut:
        print("  (new files over %d lines are shown as outlines and long diffs are shortened. The checks above ran on "
              "the full code; read the rest before you pass: board diff ID PATH; do not print whole files.)" % FULL_LINES)
    what = mod or ids[0]
    print("  Judge the code against the spec, not only the checks: fail code that only exists to pass a check (a "
          "special case the spec does not ask for). A wrong check is the owner's to fix (board check dispute).")
    print("Then: board pass %s --close%s --wait   or   board fail %s%s --reason \"what is wrong\" --wait" % (
        what, (" --attest " + ",".join(attest)) if attest else "", what, " --tasks T.." if mod else ""))
    if failed_any:
        print("  %d check%s failed above: fail %s." % (failed_any, "" if failed_any == 1 else "s", "those tasks" if mod else "it"))


# ------------------------------------------------------------------ R9: the reviewer's own copy

def review_target(con, me):
    """-> (name, ids) of what `me` reviews now, or (None, []). name: the held key of the module (or the task)."""
    groups = {}
    for t in core.sorted_tasks(core.all_tasks(con)):
        if t["status"] == "testing" and t["reviewer"] == me:
            groups.setdefault(t["module"] or "", []).append(t["id"])
    for mod, ids in sorted(groups.items()):
        if mod:
            return gitmod.key_for(ids, mod), ids
        return gitmod.key_for(ids[:1], None), ids[:1]
    return None, []


def runner_call(req, timeout):
    """One request to the root service's runner socket -> (rc, output)."""
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout + 60)
    buf = b""
    try:
        s.connect(os.environ["BOARD_RUNNER"])
        s.sendall((json.dumps(req) + "\n").encode())
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    except OSError as e:
        return 126, "the sandbox runner is not reachable (%s); the owner runs: setup.sh start" % e
    finally:
        s.close()
    try:
        r = json.loads(buf.decode("utf-8", "replace"))
        return int(r["rc"]), str(r.get("out", ""))
    except (ValueError, KeyError, TypeError):
        return 126, "the sandbox runner gave no answer"


def end_review_copy(name):
    if os.environ.get("BOARD_RUNNER"):
        runner_call({"argv": [], "review": name, "end": True}, 30)
    elif gitmod.local():
        gitmod.call("review-end", name=name)


def end_stale_reviews(con):
    """Pass, fail, a reopened review or a new one: a review copy whose review is over is removed, so the reviewer
    is out of the role and a later review starts from a fresh copy."""
    try:
        rows = con.execute("SELECT name, ids, reviewer FROM review_copies").fetchall()
    except sqlite3.OperationalError:
        return
    for r in rows:
        if review_target(con, r["reviewer"]) == (r["name"], json.loads(r["ids"] or "[]")):
            continue
        try:
            end_review_copy(r["name"])
        except core.Refuse:
            continue  # tried again after the next command
        with core.tx(con):
            con.execute("DELETE FROM review_copies WHERE name=?", (r["name"],))


def cmd_review_status(con, a, me):
    end_stale_reviews(con)
    name, ids = review_target(con, me) if me and me != "owner" else (None, [])
    if not name:
        print("not reviewing")
        return
    print("REVIEWING %s: %s. Your shell runs in a review copy of this code (board review-shell); the project is "
          "read-only for you until you pass or fail it." % (name, ", ".join(ids)))


def cmd_review_shell(con, a, me):
    """R9: the reviewer runs code only in its own copy of the code under review (main + the held bytes), as the
    sandbox user: what that code does never reaches the reviewer, the project or the board. Kept for the whole
    review, removed at pass or fail; each review starts from a fresh copy."""
    end_stale_reviews(con)
    if me == "owner":
        raise core.Refuse("the owner reviews nothing: review-shell is the reviewer's shell during a review")
    name, ids = review_target(con, me)
    if not name:
        raise core.Refuse("you are not reviewing anything (board test MODULE starts a review)")
    if not (os.environ.get("BOARD_RUNNER") or gitmod.local()):
        raise core.Refuse("review-shell needs the board's sandbox runner (BOARD_RUNNER); the owner runs: setup.sh start")
    limit = min(max(a.timeout or float(os.environ.get("BOARD_CHECK_TIMEOUT", "120")), 1), 3600)
    row = con.execute("SELECT name FROM review_copies WHERE name=? AND reviewer=?", (name, me)).fetchone()
    run_id = None
    if not row and gitmod.enabled():  # first command of this review: a test copy of the held bytes to copy from
        tasks = core.all_tasks(con)
        mod = tasks[ids[0]]["module"] or None
        hold_ids = [t["id"] for t in core.sorted_tasks(tasks) if t["module"] == mod and t["status"] in ("testing", "passed")] \
            if mod else ids
        man = gitmod.ensure_held(con, name, hold_ids)["files"]
        gitmod.ensure_main(con)
        run_id = gitmod.call("prepare-test", files=sorted(man), source="held:" + name)["run"]
    try:
        if os.environ.get("BOARD_RUNNER"):
            req = {"argv": ["sh", "-c", a.command], "timeout": limit, "review": name}
            if run_id:
                req["run"] = run_id
            rc, out = runner_call(req, limit)
        else:  # tests: gitops in-process (BOARD_GIT_LOCAL), so git is on and the copy comes from the test copy
            rc, out = local_group(a.command, gitmod.call("review-dir", name=name, run=run_id or "")["dir"], limit)
    finally:
        if run_id:
            gitmod.call("end-test", run=run_id)
    if not row:
        with core.tx(con):
            con.execute("INSERT OR REPLACE INTO review_copies(name, ids, reviewer, ts) VALUES(?,?,?,?)",
                        (name, json.dumps(ids), me, time.time()))
    print("(review copy of %s: runs as the sandbox user; nothing here reaches the project)" % name)
    if out:
        print(out.rstrip("\n"))
    if rc == 124 and out.startswith("timed out"):
        return
    if rc:
        print("[exit code %d]" % rc)


def local_group(command, cwd, limit):
    """Tests without the root service: the command in its own process group, killed whole at the timeout."""
    import signal
    p = subprocess.Popen(["sh", "-c", command], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True, env=dict(os.environ, CI="1"))
    try:
        data, _ = p.communicate(timeout=limit)
        return p.returncode, data.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return 124, "timed out after %g s" % limit


def refuse_changed(con, ids, mod):
    """R7: pass only what was reviewed: a held file edited since the review started sends it back to testing."""
    if not gitmod.enabled():
        return
    key = gitmod.key_for(ids, mod)
    if gitmod.call("held", key=key)["manifest"] is None:
        return
    changed = gitmod.call("changed", key=key)["files"]
    if changed:
        raise core.Refuse("%s changed during review: test it again (board test %s)" % (", ".join(changed), key))


def pass_many(con, a, me, ids, mod, close):
    tasks = core.all_tasks(con)
    refuse_changed(con, ids, mod)
    att = attest_for(getattr(a, "attest", ""), ids)
    for tid in ids:
        t = tasks[tid]
        if t["status"] != "testing" or t["reviewer"] != me:
            raise core.Refuse("%s is %s, not under your review" % (tid, core.state_of(t, tasks).lower()))
        probs = pass_problems(con, t, att[tid], mod is None)
        if probs:
            raise core.Refuse("; ".join(probs))
    for tid in ids:
        quiet(core.cmd_pass, con, argparse.Namespace(id=tid, force=False, note=getattr(a, "note", "") or ""), me)
    print("PASSED %s%s." % (("module %s: " % mod) if mod else "", ", ".join(ids)))
    if gitmod.enabled():
        if mod:  # tasks of the module passed earlier (a partial fail) go out with it
            after = core.all_tasks(con)
            ids = [t["id"] for t in core.sorted_tasks(after) if t["module"] == mod and t["status"] == "passed"]
        gitmod.ship(con, me, ids, mod)
    elif close:
        close_tasks(con, me, ids, "passed review by %s" % me)
    else:
        files = sorted({f for tid in ids for f in (core.jl(tasks[tid]["changed"]) or core.jl(tasks[tid]["files"]))})
        print("  Push now: board lock git; git add ONLY %s; one-line commit; git pull --rebase; git push; board unlock git;"
              % " ".join(files))
        print('  then: board done %s --result "pushed <short hash>"' % (mod or ids[0]))


def close_tasks(con, me, ids, result):
    for tid in ids:
        quiet(core.cmd_done, con, argparse.Namespace(id=tid, force=False, no_review=False, result=result, changed=""), me)
    with core.tx(con):
        for tid in ids:
            extra.clear_takeover(con, tid)
    after = core.all_tasks(con)
    free = sorted({x["id"] for tid in ids for x in core.dependants(tid, after) if x["status"] == "todo" and not core.unmet(x, after)})
    print("DONE %s.%s" % (", ".join(ids), ("  Now unblocked: " + ", ".join(free)) if free else ""))
    chain(con, me)


def fail_module(con, a, me, mod):
    tasks = core.all_tasks(con)
    ids, _ = targets(con, tasks, mod, me)
    named = [core.norm_id(x) for x in (getattr(a, "tasks", "") or "").split(",") if x.strip()]
    if not named:
        raise core.Refuse('name the failing tasks: board fail %s --tasks T3,T5 --reason "what is wrong"' % mod)
    wrong = [x for x in named if x not in ids]
    if wrong:
        raise core.Refuse("%s not under your review in module %s (under review: %s)" % (", ".join(wrong), mod, ", ".join(ids)))
    rest = [x for x in ids if x not in named]
    att = attest_for(getattr(a, "attest", ""), rest)
    for tid in rest:  # everything is checked before anything changes
        probs = pass_problems(con, tasks[tid], att[tid], False)
        if probs:
            raise core.Refuse("the tasks you do not fail pass: " + "; ".join(probs))
    gitmod.forget(con, mod)
    one = wrap_fail(core.cmd_fail, modules=False)
    for tid in named:
        ns = argparse.Namespace(id=tid, reason=getattr(a, "reason", "") or "", force=False, note="",
                                check=getattr(a, "check", 0) if len(named) == 1 else 0,
                                at=getattr(a, "at", "") if len(named) == 1 else "",
                                excerpt=getattr(a, "excerpt", "") if len(named) == 1 else "")
        quiet(one, con, ns, me)
    print("FAILED %s: back to %s with your reason." % (", ".join(named), ", ".join(sorted({tasks[x]["owner"] for x in named}))))
    if rest:
        for tid in rest:
            quiet(core.cmd_pass, con, argparse.Namespace(id=tid, force=False, note=""), me)
        print("PASSED %s." % ", ".join(rest))
        if gitmod.enabled():
            print("  They are pushed with module %s once %s pass." % (mod, ", ".join(named)))
            chain(con, me)
            return
        if getattr(a, "close", False):
            close_tasks(con, me, rest, "passed review by %s" % me)
            return
        print('  Push them, then: board done %s --result "pushed <short hash>"' % mod)
    chain(con, me)


def wrap_done(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        mod = None if core.norm_id(a.id) in tasks else resolve_module(con, a.id)
        tid = core.norm_id(a.id)
        if not mod and gitmod.enabled() and getattr(a, "no_review", False) and tid in tasks \
                and tasks[tid]["status"] == "claimed" and tasks[tid]["owner"] == me:
            if me != "owner":
                # --no-review would ship the agent's own bytes with nobody else looking at them: only a task
                # that holds no files at all may close this way, and then nothing is shipped.
                if gitmod.files_for(con, [tid]):
                    raise core.Refuse("%s holds files, so it needs another agent's review: board submit %s --as %s "
                                      "--result \"...\" --changed file1,file2 --how \"how to test it\"" % (tid, tid, me))
                gitmod.forget(con, tid)
                return orig(con, a, me)
            gitmod.forget(con, tid)  # a fresh hold of exactly what is finished now
            gitmod.ship(con, me, [tid], None, close=lambda result: orig(con, argparse.Namespace(
                id=tid, force=False, no_review=True, result=(a.result or "") + (" | " if a.result else "") + result,
                changed=getattr(a, "changed", "") or ""), me))
            return
        if not mod:
            return orig(con, a, me)
        ids = [t["id"] for t in core.sorted_tasks(tasks) if t["module"] == mod and t["status"] == "passed" and t["reviewer"] == me]
        if not ids:
            raise core.Refuse("no passed task of module %s waits for you to finish it" % mod)
        close_tasks(con, me, ids, a.result or "")
    return run


def wrap_submit(orig):
    def run(con, a, me):
        tid = core.norm_id(a.id)
        t = core.all_tasks(con).get(tid)
        if not t and resolve_module(con, a.id):
            return batch_submit(con, a, me, resolve_module(con, a.id))
        if t and t["status"] == "claimed" and t["owner"] == me and not (me == "owner" and getattr(a, "force", False)):
            prob = plan.independence_problem(con, t)
            prob = prob or plan.dependency_problem(con, t)
            if prob:
                raise core.Refuse(prob)
            if plan.children(con, tid) and not plan.parts_ready(con, tid):
                print("checks of %s run once every split part is submitted; it waits for review until then" % tid)
                return orig(con, a, me)
            failed, total, lines = run_checks(con, tid, me)
            if failed:
                for line in lines:
                    print(line)
                plan.split_hint(con, me)
                raise core.Refuse("%d of %d checks of %s failed. Fix it and submit again. If a check contradicts the "
                                  "spec, do not bend your code to it: board check dispute %s %s \"why\""
                                  % (failed, total, tid, tid, first_failed(con, tid) or "N"))
            if total:
                print("checks: %d of %d passed (run by the board)" % (total, total))
        orig(con, a, me)
    return run


def cmd_wait(con, a, me):
    """Blocks until there is something for this agent (or nothing is left at all), then hands it over. One command
    instead of a polling loop; it keeps the agent marked alive while it waits."""
    if not me or me == "owner":
        raise core.Refuse("board wait is for agents: board wait --as A1")
    if project.phase(con) == "planning" and not project.wait_planning(con, a, me):
        return
    if not core.active_task(core.all_tasks(con), me) and project.request_for(con, me):
        return  # the gate printed the owner's request: plan it now instead of waiting
    plan.auto_balance(con)
    if not core.active_task(core.all_tasks(con), me) and not offers(con, me)[0]:
        hint = alone_hint(con, me)
        last = con.execute("SELECT detail FROM events WHERE kind='alone_hint' AND actor=? ORDER BY id DESC LIMIT 1",
                           (me,)).fetchone()
        if hint and (not last or json.loads(last["detail"] or "{}").get("text") != hint):
            with core.tx(con):  # said once at once, instead of waiting minutes for an agent who is away
                core.add_event(con, me, "alone_hint", "", text=hint)
            print(hint)
            return
    limit = a.timeout or WAIT_SECONDS
    t0 = last_sweep = time.time()
    while True:
        tasks = core.all_tasks(con)
        if core.active_task(tasks, me):
            break
        req = project.request_for(con, me)
        if req:
            print(project.request_banner(req))
            return
        items, _, _ = offers(con, me)
        if items or not any(t["status"] not in ("done", "proposed") for t in tasks.values()):
            break
        if time.time() - t0 >= limit:
            print("Still nothing for you after %d s. Run board wait again." % limit)
            return
        time.sleep(2)
        con.execute("UPDATE agents SET last_seen=? WHERE name=?", (time.time(), me))
        if time.time() - last_sweep >= 30:
            quiet(extra.sweep, con, me)
            last_sweep = time.time()
    tasks = core.all_tasks(con)
    pings = core.collect_pings(con, me)
    if pings:
        print("== NEW SINCE YOUR LAST CHECK ==")
        for ev in pings:
            print("  " + core.ping_text(ev, tasks, me))
    next_step(con, me)


# ============================ batch work per module: fewer turns, the same rules per task (2026-11-24)

def mine_claimed(con, me):
    return [t["id"] for t in core.sorted_tasks(core.all_tasks(con)) if t["status"] == "claimed" and t["owner"] == me]


def batch_claim(con, me, mod):
    """Claim every task of the module that is ready now (and does not share a file with another one picked), and print
    all their briefs. Each task keeps its own checks, diff and review; only the turns are saved."""
    with core.tx(con):
        tasks = core.all_tasks(con)
        mine = core.active_task(tasks, me)
        if mine:
            raise core.Refuse("you are already on %s. Finish it first." % mine["id"])
        seen = core.seen_map(con)
        picked, held = [], []
        for t in core.pick_ready(tasks):
            if t["module"] != mod or (t["fix_by"] and t["fix_by"] != me and alive(con, t["fix_by"], seen)):
                continue
            if t["for_agent"] and t["for_agent"] != me:
                continue
            files = [core.norm_path(f) for f in core.jl(t["files"])]
            if any(core.overlap(x, y) for x in files for y in held):
                continue
            picked.append(t)
            held += files
        if not picked:
            raise core.Refuse("nothing in module %s is ready to start right now" % mod)
        now = time.time()
        for t in picked:
            con.execute("UPDATE tasks SET status='claimed', owner=?, claimed_at=?, fix_by=CASE WHEN fix_by=? THEN NULL "
                        "ELSE fix_by END WHERE id=?", (me, now, me, t["id"]))
            core.add_event(con, me, "claim", t["id"], batch=mod)
    ids = [t["id"] for t in picked]
    tasks = core.all_tasks(con)
    for tid in ids:
        extra.snapshot_task(con, tasks[tid])
    core.say("%s TOOK %s (module %s)" % (me, ", ".join(ids), mod))
    print("Claimed %s of module %s. Write them all, then: board submit %s --wait --result \"one line\" (submit runs "
          "every check first and says which fail)" % (", ".join(ids), mod, mod))
    for tid in ids:
        show_brief(con, me, tid)
    return ids


def batch_submit(con, a, me, mod):
    """Submit every task of the module you hold, in one go. The board runs every task's approved checks first; if one
    fails, nothing is submitted."""
    ids = mine_claimed(con, me)
    tasks = core.all_tasks(con)
    ids = [i for i in ids if tasks[i]["module"] == mod]
    if not ids:
        raise core.Refuse("you hold no task of module %s" % mod)
    bad = []
    for tid in ids:
        extra.auto_takeover(con, tasks[tid], me)
        extra.require_takeover(core.all_tasks(con)[tid], me)
        prob = plan.independence_problem(con, core.all_tasks(con)[tid])
        prob = prob or plan.dependency_problem(con, core.all_tasks(con)[tid], batch=ids)
        if prob:
            raise core.Refuse(prob + "; nothing was submitted")
        if plan.children(con, tid) and not plan.parts_ready(con, tid):
            continue  # its checks run once every split part is submitted
        failed, total, lines = run_checks(con, tid, me)
        if failed:
            bad.append(tid)
            for line in lines:
                print("%s %s" % (tid, line))
    if bad:
        raise core.Refuse("checks of %s failed, so nothing was submitted. Fix them and run board submit %s again."
                          % (", ".join(bad), mod))
    for tid in ids:
        t = core.all_tasks(con)[tid]
        changed = extra.capture_diffs(con, t, "submit")
        gitmod.record_submit(con, tid, changed)
        quiet(core.cmd_submit, con, argparse.Namespace(id=tid, force=False, result=getattr(a, "result", "") or "",
                                                       changed=",".join(changed), how=getattr(a, "how", "") or
                                                       "the board runs each task's approved checks"), me)
        with core.tx(con):
            extra.clear_takeover(con, tid)
    print("Submitted %s (module %s); every approved check passed in a board run." % (", ".join(ids), mod))
    chain(con, me)


# ------------------------------------------------------------ patches and registration

def patch_pings():
    orig = core.collect_pings

    def collect_pings(con, me):
        if CMD[0] in NO_PINGS:  # not marked seen either
            return []
        evs = [e for e in orig(con, me) if me == "owner" or e["kind"] != "agent_joined"]  # joins: the owner's news only
        evs = sorted(evs, key=lambda e: 0 if e["kind"] == "fail" else 1)  # failures first
        return group_news(evs, core.all_tasks(con))
    core.collect_pings = collect_pings
    orig_text = core.ping_text

    def ping_text(ev, tasks, me):
        """A grouped event reads as one line for the module: 'A2 is TESTING module M1: T1, T3'."""
        d = json.loads(ev["detail"] or "{}")
        ids, mod = d.get("group"), d.get("module")
        s = orig_text(ev, tasks, me)
        if not ids:
            return s
        t = tasks.get(ev["task"])
        one = '%s "%s"' % (ev["task"], t["title"]) if t else ev["task"]
        s = s.replace(one, "module %s: %s" % (mod, ", ".join(ids)), 1)
        return re.sub(r"\b(board (?:test|claim) )%s\b" % re.escape(ev["task"]), r"\g<1>" + mod, s)
    core.ping_text = ping_text


GROUPED = ("claim", "submit", "test", "pass", "done")


def group_news(evs, tasks):
    """Back-to-back news of one agent doing the same thing to tasks of one module becomes one item."""
    out = []
    for e in evs:
        t = tasks.get(e["task"])
        mod = t["module"] if t else None
        last = out[-1] if out else None
        if (last and mod and e["kind"] in GROUPED and last["kind"] == e["kind"] and last["actor"] == e["actor"]
                and last["_mod"] == mod):
            d = json.loads(last["detail"] or "{}")
            d.setdefault("group", [last["task"]]).append(e["task"])
            d["module"] = mod
            d["changed"] = sorted(set(d.get("changed") or []) | set(json.loads(e["detail"] or "{}").get("changed") or []))
            last["detail"] = json.dumps(d)
            continue
        x = dict(e)
        x["_mod"] = mod
        out.append(x)
    return out


def patch_events():
    orig = core.event_core

    def event_core(ev, tasks):
        if ev["kind"] == "auto_balance":
            d = json.loads(ev["detail"] or "{}")
            return "board dealt the next round: %s (%d task(s) left in the pool for whoever finishes first)" % (
                "; ".join("%s %s" % (k, ",".join(v)) for k, v in sorted(d.get("gave", {}).items())), d.get("pool", 0))
        if ev["kind"] == "auth_flag":
            d = json.loads(ev["detail"] or "{}")
            return "SECURITY: %s failed ID checks from OS user %s within %s min. Review: board admin failures" % (
                d.get("count"), d.get("os_user"), d.get("window_min"))
        if ev["kind"] == "alone_hint":
            return "%s was told it is the only agent here (the others are away)" % ev["actor"]
        if ev["kind"] == "dispute":
            d = json.loads(ev["detail"] or "{}")
            return "%s DISPUTES %s check %s: %s (the owner decides: board status --as owner)" % (
                ev["actor"], ev["task"], d.get("n"), d.get("reason"))
        if ev["kind"] == "dispute_kept":
            d = json.loads(ev["detail"] or "{}")
            return "the owner KEPT %s check %s as it is: make your code pass it" % (ev["task"], d.get("n"))
        if ev["kind"] == "author_review":
            d = json.loads(ev["detail"] or "{}")
            return "%s reviews module %s including its own work (%s), because %s" % (
                ev["actor"], d.get("module"), ", ".join(d.get("own", [])), d.get("why"))
        if ev["kind"] == "sibling_review":
            d = json.loads(ev["detail"] or "{}")
            return "%s reviews %s by %s, its own family (only one family exists)" % (
                ev["actor"], d.get("target"), d.get("author"))
        return orig(ev, tasks)
    core.event_core = event_core


def patch_state():
    orig = core.dump_state

    def dump_state(con):
        d = orig(con)
        d.pop("sig", None)
        d["sig"] = _sign(d)
        return d
    core.dump_state = dump_state


def register(sub, cmd):
    ORIG["render_status"] = core.render_status
    if COMPACT:
        core.render_status = render_status_compact
    core.AGENT_CMDS.update({"verify", "edit", "wait", "review-shell", "review-status"})
    plan.core, plan.v3 = core, sys.modules[__name__]
    plan.register(sub, cmd)
    project.core, project.v3 = core, sys.modules[__name__]
    project.register(sub, cmd)
    gitmod.core, gitmod.v3 = core, sys.modules[__name__]
    gitmod.register(sub, cmd)
    patch_flow()
    extra.chain = chain
    patch_after_claim()
    patch_pings()
    patch_events()
    patch_state()
    orig_export = extra.export_dashboard

    def export_dashboard(con):  # after every command: a pass or fail also ends the review copy (R9)
        end_stale_reviews(con)
        orig_export(con)
        export_backup(con)
    extra.export_dashboard = export_dashboard

    cmd("whoami", identity.cmd_whoami, "who the board thinks you are")
    switch.core = core
    switch.install(extra)  # paused boards do not sweep; the switch notice comes first (no extra agent turn)

    def admin(con, a, me):  # pause/resume belong to project switching; the rest is the identity tool
        if a.action in ("pause", "resume", "joined"):
            if os.geteuid() != 0:
                raise core.Refuse("admin commands run as root, from the owner's Docker Desktop Exec tab")
            if a.action == "joined":  # dmaos-connect: a session became this agent (the owner is told)
                with core.tx(con):
                    core.add_event(con, "board", "agent_joined", "", agent=a.name, how=a.how, tool=a.tool)
                return print("noted: %s %s" % (a.name, a.how))
            return (switch.cmd_pause if a.action == "pause" else switch.cmd_resume)(con, a, me)
        return identity.cmd_admin(con, a, me)
    sp = cmd("admin", admin, "owner tools, root only: identities, failed ID checks, reset, project pause/resume")
    sp.add_argument("action", choices=["init", "enroll", "regen", "list", "failures", "reset-board", "pause", "resume",
                                           "joined"])
    sp.add_argument("--to", default="", help="pause: the project switched to")
    sp.add_argument("--how", default="", help="joined: new, free, resume or chosen")
    sp.add_argument("--tool", default="", help="joined: the AI tool's name")
    sp.add_argument("name", nargs="?", default="")
    sp.add_argument("--agents", default="", help="OSUSER:NAME pairs, e.g. agent1:A1,agent2:A2")
    sp.add_argument("--user", default="")
    sp.add_argument("--file", default="", help="write the ID here instead of the user's home (tests)")
    sp.add_argument("--yes", action="store_true")
    sp.add_argument("--since", type=float, default=0, help="minutes")
    cmd("brief", cmd_brief, "the task on one screen: goal, files, needs, checks, last failure, context").add_argument("id", nargs="?", default="")
    sp = cmd("edit", cmd_edit, "change the brief, context or module of a task nobody started")
    sp.add_argument("id")
    for opt in ("--brief", "--ctx", "--module"):
        sp.add_argument(opt, default=None)
    sp = cmd("module", cmd_module, "modules: add, assign, unassign, remove, list")
    sp.add_argument("action", choices=["add", "assign", "unassign", "remove", "list"])
    sp.add_argument("first", nargs="?", default="")
    sp.add_argument("second", nargs="?", default="")
    sp.add_argument("--paths", default="")
    sp = cmd("setting", cmd_setting, "board settings (cross_module on|off)")
    sp.add_argument("key")
    sp.add_argument("value", nargs="?", default="")
    sp = cmd("check", cmd_check, "acceptance checks of a task: add, approve, remove, list; dispute (the agent says a "
                                 "check is wrong), keep (the owner keeps a disputed check)")
    sp.add_argument("action", choices=["add", "approve", "remove", "list", "dispute", "keep"])
    sp.add_argument("task")
    sp.add_argument("rest", nargs="*")
    sp.add_argument("--cmd", dest="check_cmd", default="", help="command to run (only runs once the owner approves it)")
    sp = cmd("wait", cmd_wait, "wait (without polling) until there is work or a review for you")
    sp.add_argument("--timeout", type=float, default=0, help="seconds (default %d)" % WAIT_SECONDS)
    sp = cmd("verify", cmd_verify, "run the approved automatic checks of the task you are testing")
    sp.add_argument("id")
    sp.add_argument("--timeout", type=float, default=0)
    sp = cmd("review-shell", cmd_review_shell, "during a review: run a shell command in your copy of the code under review")
    sp.add_argument("command")
    sp.add_argument("--timeout", type=float, default=0)
    cmd("review-status", cmd_review_status, "whether you are reviewing now (your shell then runs in the review copy)")

    def opt(name, *flags, **kw):
        s = sub.choices.get(name)
        if s is not None:
            s.add_argument(*flags, **kw)
    opt("claim", "--force", action="store_true", help="owner only: take the task over from the agent holding it")
    opt("add", "--module", default="")
    opt("add", "--brief", default="")
    opt("add", "--ctx", default="")
    opt("add", "--size", default="", help="S, M, L or XL: how much code the task needs (S under 50 lines, "
                                         "M 50-150, L 150-400, XL more); the board's estimate uses it")
    opt("status", "--full", action="store_true")
    opt("pass", "--attest", default="")
    opt("fail", "--check", type=int, default=0)
    opt("fail", "--at", default="")
    opt("fail", "--excerpt", default="")
    opt("fail", "--tasks", default="", help="module review: the tasks that fail (the rest pass)")
    opt("fail", "--close", action="store_true", help="module review: finish the passing tasks too")
    opt("pass", "--close", action="store_true", help="pass and finish in one step (nothing to push)")
    for name in ("submit", "pass", "fail"):
        opt(name, "--wait", action="store_true", help="afterwards, wait (without polling) for the next work")
    if "fail" in sub.choices:
        for act in sub.choices["fail"]._actions:
            if act.dest == "reason":
                act.required, act.default = False, ""
    for name, w in (("status", wrap_status), ("claim", wrap_claim), ("add", wrap_add), ("test", wrap_test),
                    ("pass", wrap_pass), ("fail", wrap_fail), ("submit", wrap_submit), ("done", wrap_done)):
        s = sub.choices.get(name)
        if s is not None:
            s.set_defaults(fn=w(s.get_default("fn")))
    for name, dest in (("claim", "ignore_files"), ("claim", "force"), ("done", "force"), ("release", "force"), ("unlock", "force"), ("test", "force"),
                       ("submit", "force"), ("pass", "force"), ("fail", "force"), ("add", "approved")):
        s = sub.choices.get(name)
        if s is not None and any(act.dest == dest for act in s._actions):
            s.set_defaults(fn=guard_owner_flags(s.get_default("fn"), (dest,)))
    for name in ("submit", "pass", "fail"):
        s = sub.choices.get(name)
        if s is not None:
            s.set_defaults(fn=with_wait(s.get_default("fn")))
    s = sub.choices.get("heartbeat")
    if s is not None:
        orig_hb = s.get_default("fn")

        def heartbeat(con, a, me):
            orig_hb(con, a, me)
            plan.split_hint(con, me)
        s.set_defaults(fn=heartbeat)
    helpmod.core = core
    sys.argv[1:] = helpmod.owner_flag(sys.argv[1:])  # --owner works without the client too
    helpmod.register(sub, cmd)
    project.ALLOWED.update(("help", "review-status") + helpmod.OWNER_CMDS)  # they explain themselves in any phase
    project.wrap_all(sub)  # last: the planning gate wraps every command


def with_wait(orig):
    """submit/pass/fail --wait: the command, then board wait, in ONE tool call (one model turn fewer)."""
    def run(con, a, me):
        wait = bool(getattr(a, "wait", False))
        WAITING[0] = wait
        orig(con, a, me)
        if wait:
            cmd_wait(con, argparse.Namespace(timeout=0), me)
    return run
