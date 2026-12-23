#!/usr/bin/env python3
"""board - shared task board for agents working in one project.

Two (or more) agents share this project. The board makes sure they never take the
same task, never start a task before the tasks it needs are done, and hear about
each other's moves. Run 'board help' for the quick guide.

Every command except status / show / locks / watch / export needs  --as NAME
(A1, A2, ... or owner).
"""
import argparse
import html
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.realpath(__file__))
DB_PATH = os.environ.get("BOARD_DB", "/var/lib/board/board.db")
OUT_DIR = os.environ.get("BOARD_OUT", HERE)
TZ_NAME = os.environ.get("BOARD_TZ_NAME", "UTC")
TZ = timezone(timedelta(minutes=int(os.environ.get("BOARD_TZ_MINUTES", "0"))))
LOCK_MINUTES = int(os.environ.get("BOARD_LOCK_MINUTES", "30"))
SILENT_MINUTES = int(os.environ.get("BOARD_SILENT_MINUTES", "60"))
CONTAINER_LOG = os.environ.get("BOARD_CONTAINER_LOG", "/proc/1/fd/1")
ROOT = os.environ.get("BOARD_ROOT", os.path.realpath(os.path.join(HERE, "..", "..")))
SKIP_DIRS = {"node_modules", ".next", ".git", "__pycache__"}
REQUIRE_REVIEW = os.environ.get("BOARD_REQUIRE_REVIEW", "1") != "0"
HELD = ("claimed", "review", "testing", "passed")  # statuses that keep a task's files reserved

RANK = {"IN PROGRESS": 0, "TESTING": 1, "PASSED": 2, "IN REVIEW": 3, "READY": 4, "WAITING": 5,
        "PROPOSED": 6, "DONE": 7}
AGENT_CMDS = {"next", "claim", "done", "release", "add", "approve", "remove",
              "needs", "post", "inbox", "lock", "unlock", "submit", "test", "pass", "fail"}
PENDING_LOG = []
_EXT = []


def ext():
    # New features live in board_extra.py and board_web.py next to this file; loaded on first use.
    if not _EXT:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import board_extra
        board_extra.core = sys.modules[__name__]
        _EXT.append(board_extra)
    return _EXT[0]


# ------------------------------------------------------------------- hooks
# The extension files (board_extra, board_v3, board_project, board_git, board_switch) change what the board does
# only through these named hooks, added once when they load. No file replaces a function of this one.
HOOKS = {
    "event_text": [],     # fn(ev, tasks) -> text or None: the text of an event kind the core does not know. Asked
                          # newest first, so a file loaded later can take over a kind; the first text wins.
    "ping_line": [],      # fn(text, ev, tasks, me) -> text: changes the news line an agent reads, in the order added.
    "before_pings": [],   # fn(con, me): runs before the news is collected (the project-switch notice).
    "skip_pings": [],     # fn(con, me) -> True: no news for this command, and none marked seen.
    "pings": [],          # fn(evs, con, me) -> evs: filters, sorts or groups the news, in the order added.
    "state": [],          # fn(t, tasks) -> state or None: a status the core does not know (INCOMPLETE).
    "who": [],            # fn(t, seen) -> label or None: the "who" text for such a status.
    "saved_state": [],    # fn(d) -> d: changes the board state before it is saved (the signature).
    "after_claim": [],    # fn(con, me): runs at the end of board_extra.after_claim.
    "done": [],           # fn(con, me): runs after a task was finished (board_audit: was it the last one?).
    "sweep": [],          # fn(con): upkeep at the start of every command.
    "skip_sweep": [],     # fn(con, me) -> True: skip the inactivity sweep (a paused board).
    "before_export": [],  # fn(con): runs before the dashboard files are written, after every command.
    "after_export": [],   # fn(con): runs after they are written.
}
REPLACE = {               # one whole replacement each; None means this file's (or board_extra's) own
    "waiting_reviews": None,  # fn(tasks, me): the reviews an agent may take
    "render_status": None,    # fn(con): the status screen (board_v3's compact one)
    "chain": None,            # fn(con, me): what an agent gets after finishing work (board_extra.chain)
    "early": None,            # fn(con, t, tasks): may t start although a need is unfinished (board_early)
    "parked": None,           # fn(t, tasks): a passed task that only waits to ship with its module (2026-12-17)
}


def add_hook(name, fn):
    HOOKS[name].append(fn)


def set_hook(name, fn):
    if name not in REPLACE:
        raise KeyError(name)
    REPLACE[name] = fn


def add_held(status):
    """A status that keeps a task's files reserved (board_extra adds 'incomplete')."""
    global HELD
    if status not in HELD:
        HELD = tuple(HELD) + (status,)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, n INTEGER, title TEXT NOT NULL, note TEXT DEFAULT '',
  needs TEXT DEFAULT '[]', files TEXT DEFAULT '[]', status TEXT NOT NULL,
  owner TEXT, created_by TEXT, created_at REAL, claimed_at REAL, done_at REAL,
  result TEXT DEFAULT '', changed TEXT DEFAULT '[]', reviewer TEXT, how TEXT DEFAULT '', stage_at REAL);
CREATE TABLE IF NOT EXISTS agents(
  name TEXT PRIMARY KEY, last_seen REAL, last_event INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, kind TEXT,
  task TEXT DEFAULT '', detail TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS locks(
  name TEXT PRIMARY KEY, holder TEXT, ts REAL, until REAL);
"""


class Refuse(Exception):
    """A move the board will not allow. The message says why."""


# ---------------------------------------------------------------- database

class tx:
    """with tx(con): ...  is one atomic, exclusive write; it rolls back on any error."""

    def __init__(self, con):
        self.con = con

    def __enter__(self):
        self.con.execute("BEGIN IMMEDIATE")
        return self.con

    def __exit__(self, et, ev, tb):
        self.con.execute("COMMIT" if et is None else "ROLLBACK")
        return False


def state_path():
    return os.path.join(OUT_DIR, "state.json")


def connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    have = [r['name'] for r in con.execute('PRAGMA table_info(tasks)')]
    for col, ddl in (('changed', "TEXT DEFAULT '[]'"), ('reviewer', 'TEXT'), ('how', "TEXT DEFAULT ''"), ('stage_at', 'REAL')):
        if col not in have:
            try:
                con.execute('ALTER TABLE tasks ADD COLUMN %s %s' % (col, ddl))
            except sqlite3.OperationalError:
                pass  # another agent added it a moment ago
    ext().migrate(con)
    if (not con.execute("SELECT 1 FROM tasks LIMIT 1").fetchone()
            and not con.execute("SELECT 1 FROM events LIMIT 1").fetchone()
            and not con.execute("SELECT 1 FROM agents LIMIT 1").fetchone()):
        restore(con)  # only a truly fresh database is restored; never overwrite live agent cursors
    return con


def restore(con):
    """The container was rebuilt: bring the board back from the saved copy."""
    data = ext().load_state(state_path())
    if not data:
        return
    with tx(con):
        if (con.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() or con.execute("SELECT 1 FROM events LIMIT 1").fetchone()
                or con.execute("SELECT 1 FROM agents LIMIT 1").fetchone()):
            return  # another agent restored it a moment ago
        for table in ("tasks", "agents", "events"):
            for row in data.get(table, []):
                cols = list(row)
                con.execute(
                    "INSERT OR REPLACE INTO %s(%s) VALUES(%s)"
                    % (table, ",".join(cols), ",".join("?" * len(cols))),
                    [row[c] for c in cols])
    if any(data.get(k) for k in ("tasks", "agents", "events")):
        print("(board restored from state.json)", file=sys.stderr)


# ----------------------------------------------------------------- helpers

def jl(s):
    try:
        return json.loads(s or "[]")
    except ValueError:
        return []


def clock(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M") if ts else "-"


def ago(ts):
    if not ts:
        return "-"
    s = int(time.time() - ts)
    if s < 60:
        return "just now"
    if s < 3600:
        return "%dm ago" % (s // 60)
    if s < 86400:
        return "%dh ago" % (s // 3600)
    return "%dd ago" % (s // 86400)


def trunc(s, n):
    return s if len(s) <= n else s[: n - 3] + "..."


def norm_id(s):
    return s.strip().upper()


def parse_ids(s):
    out = []
    for x in (s or "").replace(" ", ",").split(","):
        x = norm_id(x)
        if x and x not in out:
            out.append(x)
    return out


def norm_path(p):
    p = p.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def overlap(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def say(text):
    """Queue a line for the container's log (shows in Docker Desktop > Logs)."""
    PENDING_LOG.append(text)


def flush_log():
    if not PENDING_LOG:
        return
    try:
        with open(CONTAINER_LOG, "a") as f:
            for line in PENDING_LOG:
                f.write("[board %s] %s\n" % (clock(time.time()), line))
    except OSError:
        pass
    del PENDING_LOG[:]


# ------------------------------------------------------------- task logic

def all_tasks(con):
    return {r["id"]: r for r in con.execute("SELECT * FROM tasks ORDER BY n")}


def unmet(t, tasks):
    """Tasks that t needs which are not done yet."""
    return [d for d in jl(t["needs"]) if d in tasks and tasks[d]["status"] != "done"]


def dependants(tid, tasks):
    return [x for x in tasks.values() if tid in jl(x["needs"])]


def state_of(t, tasks):
    for fn in HOOKS["state"]:
        s = fn(t, tasks)
        if s:
            return s
    s = t["status"]
    if s == "done":
        return "DONE"
    if s == "claimed":
        return "IN PROGRESS"
    if s == "proposed":
        return "PROPOSED"
    if s == "review":
        return "IN REVIEW"
    if s == "testing":
        return "TESTING"
    if s == "passed":
        return "PASSED"
    return "WAITING" if unmet(t, tasks) else "READY"


def active_task(tasks, name):
    for t in tasks.values():
        if t["status"] == "claimed" and t["owner"] == name:
            return t
        if t['status'] in ('testing', 'passed') and t['reviewer'] == name:
            if t['status'] == 'passed' and REPLACE["parked"] and REPLACE["parked"](t, tasks):
                continue  # it waits for its module, not for its reviewer
            return t
    return None


def waiting_reviews(tasks, me):
    # Modules another agent finished that wait for a tester, oldest first.
    if REPLACE["waiting_reviews"]:
        return REPLACE["waiting_reviews"](tasks, me)
    out =[t for t in tasks.values() if t['status'] == 'review' and t['owner'] != me]
    return sorted(out, key=lambda t: t['stage_at'] or 0)


def file_conflicts(t, tasks):
    """(task, owner, file) for every file t touches that another running task holds."""
    mine = [norm_path(f) for f in jl(t["files"])]
    out = []
    for o in tasks.values():
        if o["id"] == t["id"] or o["status"] not in HELD:
            continue
        for f in jl(o["files"]):
            for m in mine:
                if overlap(m, norm_path(f)):
                    out.append((o["id"], o["owner"], f))
    return out


def ready_list(tasks):
    """Approved tasks whose needs are all done. Tasks that unblock the most others first."""
    out = [t for t in tasks.values() if t["status"] == "todo" and not unmet(t, tasks)]
    out.sort(key=lambda t: (-len(dependants(t["id"], tasks)), t["n"]))
    return out


def pick_ready(tasks):
    return [t for t in ready_list(tasks) if not file_conflicts(t, tasks)]


def reaches(start, target, tasks):
    """True if start needs target, directly or through other tasks (or is target)."""
    seen, stack = set(), [start]
    while stack:
        x = stack.pop()
        if x == target:
            return True
        if x in seen or x not in tasks:
            continue
        seen.add(x)
        stack.extend(jl(tasks[x]["needs"]))
    return False


def handoff_from(t, tasks, me):
    # Finished tasks that t needs which another agent did.
    return [tasks[d] for d in jl(t['needs'])
            if d in tasks and tasks[d]['status'] == 'done' and tasks[d]['owner'] not in (None, me)]


def handoff_block(t, tasks, me):
    out = []
    for x in handoff_from(t, tasks, me):
        files = jl(x['changed']) or jl(x['files'])
        out.append('  %s "%s" was done by %s%s' % (x['id'], x['title'], x['owner'], (' - ' + x['result']) if x['result'] else ''))
        out.append('    files they wrote: %s' % (', '.join(files) or '(none recorded - ask them with board post)'))
    if out:
        out = (['HANDOFF - skim this before you write any code:'] + out + [
            '  The code map in your brief has their names and inputs. Open one of those files only for what the map does not show.',
            '  If something is unclear, ask: board post "..." --as %s  If it is wrong: board bug TASK "..." (do not silently rewrite their code).' % (me or 'YOU')])
    return out


def blockers_text(t, tasks):
    parts = []
    for d in unmet(t, tasks):
        x = tasks[d]
        parts.append("%s (%s)" % (d, "%s is on it" % x["owner"] if x["status"] == "claimed" else
                                  state_of(x, tasks).lower() if x["status"] in HELD else "not started"))
    return ", ".join(parts)


def dep_label(t, tasks):
    needs = jl(t["needs"])
    if not needs:
        return "independent"
    parts = []
    for d in needs:
        x = tasks.get(d)
        parts.append("%s (%s)" % (d, "done" if (x is None or x["status"] == "done") else "open"))
    return "needs " + ", ".join(parts)


def who_label(t, seen):
    for fn in HOOKS["who"]:
        s = fn(t, seen)
        if s:
            return s
    if t["status"] == "claimed":
        s = "%s, %s" % (t["owner"], ago(t["claimed_at"]))
        last = seen.get(t["owner"])
        if last and time.time() - last > SILENT_MINUTES * 60:
            s += "  ** %s silent %s - stuck? **" % (t["owner"], ago(last))
        return s
    if t['status'] == 'review':
        return '%s wrote it; waits for the other agent to test it (%s)' % (t['owner'], ago(t['stage_at']))
    if t['status'] == 'testing':
        return '%s is testing it; %s wrote it (%s)' % (t['reviewer'], t['owner'], ago(t['stage_at']))
    if t['status'] == 'passed':
        parked = REPLACE["parked"] and REPLACE["parked"](t, {})
        return '%s; %s wrote it (%s)' % ("passed, its push waits" if parked else "%s is pushing it" % t['reviewer'], t['owner'], ago(t['stage_at']))
    if t["status"] == "done":
        return "done by %s, %s" % (t["owner"] or "-", ago(t["done_at"]))
    return "-"


def sorted_tasks(tasks):
    return sorted(tasks.values(), key=lambda t: (RANK[state_of(t, tasks)], t["n"]))


def seen_map(con):
    return {r["name"]: r["last_seen"] for r in con.execute("SELECT name,last_seen FROM agents")}


def live_locks(con):
    return con.execute("SELECT * FROM locks WHERE until>? ORDER BY name", (time.time(),)).fetchall()


# ------------------------------------------------------- events and pings

def last_n(con):
    """The highest task number so far. A removed task keeps its number: a new one must not find the old one's checks."""
    return max(con.execute("SELECT COALESCE(MAX(n),0) FROM tasks").fetchone()[0],
               con.execute("SELECT COALESCE(MAX(CAST(substr(task,2) AS INTEGER)),0) FROM events WHERE kind='remove' AND "
                           "task GLOB 'T[0-9]*' AND substr(task,2) NOT GLOB '*[^0-9]*'").fetchone()[0])


def add_event(con, actor, kind, task="", **detail):
    con.execute("INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)",
                (time.time(), actor, kind, task, json.dumps(detail)))


def event_core(ev, tasks):
    for fn in reversed(HOOKS["event_text"]):
        s = fn(ev, tasks)
        if s:
            return s
    return _event_core(ev, tasks)


def _event_core(ev, tasks):
    a, k, tid = ev["actor"], ev["kind"], ev["task"]
    d = json.loads(ev["detail"] or "{}")
    t = tasks.get(tid)
    title = (' "%s"' % t["title"]) if t else ""
    if k == "add":
        return "%s %s %s%s" % (a, "proposed" if d.get("status") == "proposed" else "added", tid, title)
    if k == "approve":
        return "%s approved %s%s" % (a, tid, title)
    if k == "claim":
        return "%s TOOK %s%s" % (a, tid, title)
    if k == "done":
        s = "%s FINISHED %s%s" % (a, tid, title)
        return s + (" - %s" % d["result"] if d.get("result") else "")
    if k == "release":
        s = "%s released %s%s" % (a, tid, title)
        return s + (" (it was held by %s)" % d["was"] if d.get("forced") else "")
    if k == 'submit':
        return '%s SUBMITTED %s%s for testing' % (a, tid, title)
    if k == 'test':
        return '%s is TESTING %s%s' % (a, tid, title)
    if k == 'pass':
        s = '%s PASSED %s%s' % (a, tid, title)
        return s + (' - %s' % d['note'] if d.get('note') else '')
    if k == 'fail':
        return '%s FAILED %s%s: %s' % (a, tid, title, d.get('reason', ''))
    if k == "remove":
        return "%s removed %s" % (a, tid)
    if k == "needs":
        return "%s changed what %s needs" % (a, tid)
    if k == "msg":
        return "%s says: %s" % (a, d.get("text", ""))
    if k == "unlock":
        return "the owner unlocked the board after a break-in. News from before this line may be false; board status is right"
    if k == "check":
        return "%s changed the checks of %s after its review%s" % (a, tid, title)
    return "%s %s %s" % (a, k, tid)


def indented(text, pad="    "):
    """Agent-written text can hold newlines: every continuation line is indented, so it can never begin a line of
    its own at column 0 and pass for a board directive."""
    return ("\n" + pad).join(str(text).splitlines()) if text else text


def ping_text(ev, tasks, me):
    """What another agent's move means for the agent reading it."""
    s = indented(_ping_text(ev, tasks, me))
    for fn in HOOKS["ping_line"]:
        s = fn(s, ev, tasks, me)
    return s


def _ping_text(ev, tasks, me):
    core = event_core(ev, tasks)
    if me == "owner":
        return "[%s] %s" % (clock(ev["ts"]), core)
    d = json.loads(ev["detail"] or "{}")
    mine = active_task(tasks, me)
    k = ev["kind"]
    if k == "claim":
        core += ". It is taken - do not start it."
        if mine:
            core += " You are on %s: stay on it until it is done." % mine["id"]
        else:
            ready = [t["id"] for t in pick_ready(tasks)]
            if ready:
                core += " Free for you now: %s." % ", ".join(ready)
            else:
                core += " Nothing else is free right now."
    elif k == "done":
        un = []
        for u in d.get("unblocked", []):
            x = tasks.get(u)
            if x is None:
                continue
            if x["status"] == "todo":
                un.append(u)
            elif x["status"] == "claimed":
                un.append("%s (taken by %s)" % (u, x["owner"]))
        if d.get('changed'):
            core += '. Files: ' + ', '.join(d['changed'][:5]) + (' ...' if len(d['changed']) > 5 else '')
        if un:
            core += ". Now unblocked: %s" % ", ".join(un)
        if mine:
            core += ". You stay on %s until it is done; other work waits in the queue." % mine["id"]
        else:
            core += ". Run: board next --as %s" % me
    elif k == 'submit':
        files = d.get('changed') or []
        if files:
            core += '. Files: ' + ', '.join(files[:5]) + (' ...' if len(files) > 5 else '')
        if d.get('how'):
            core += '. How to test: %s' % d['how']
        if mine:
            core += '. You are on %s: finish it first, then run: board test %s --as %s' % (mine['id'], ev['task'], me)
        else:
            core += '. Run now: board test %s --as %s' % (ev['task'], me)
    elif k == 'test':
        core += '. Do not edit those files until the test is finished.'
    elif k == 'pass':
        core += '. It is being pushed now.'
    elif k == 'fail':
        core += '. Take it back when you are free: board claim %s --as %s' % (ev['task'], me)
    elif k == "release":
        core += ". It is open again."
    return "[%s] %s" % (clock(ev["ts"]), core)


def collect_pings(con, me):
    for fn in HOOKS["before_pings"]:
        fn(con, me)
    if any(fn(con, me) for fn in HOOKS["skip_pings"]):
        return []
    evs = _collect_pings(con, me)
    for fn in HOOKS["pings"]:
        evs = fn(evs, con, me)
    return evs


def _collect_pings(con, me):
    row = con.execute("SELECT last_event FROM agents WHERE name=?", (me,)).fetchone()
    last = row["last_event"] if row else 0
    top = con.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
    evs = con.execute("SELECT * FROM events WHERE id>? AND id<=? AND actor!=? ORDER BY id",
                      (last, top, me)).fetchall()
    con.execute("UPDATE agents SET last_event=? WHERE name=?", (top, me))
    return evs


# --------------------------------------------------------------- rendering

def table(headers, rows):
    widths = [len(h) for h in headers]
    for r in rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], len(c))
    fmt = "  ".join("%%-%ds" % w for w in widths)
    out = [fmt % tuple(headers), "  ".join("-" * w for w in widths)]
    out += [fmt % tuple(r) for r in rows]
    return "\n".join(line.rstrip() for line in out)


def render_status(con, plain=False):
    """The status screen; plain=True: this file's own table, even when another one replaces it."""
    if REPLACE["render_status"] and not plain:
        return REPLACE["render_status"](con)
    tasks = all_tasks(con)
    seen = seen_map(con)
    head = "BOARD  %s %s" % (clock(time.time()), TZ_NAME)
    if not tasks:
        return head + '\n(no tasks yet - add one with: board add "title" --as owner)'
    counts = {}
    for t in tasks.values():
        s = state_of(t, tasks)
        counts[s] = counts.get(s, 0) + 1
    summary = ", ".join("%d %s" % (counts[s], s.lower()) for s in RANK if counts.get(s))
    rows = [(t["id"], state_of(t, tasks), trunc(t["title"], 46), dep_label(t, tasks), who_label(t, seen))
            for t in sorted_tasks(tasks)]
    lines = [head, summary, "", table(("ID", "STATE", "TASK", "DEPENDENCY", "WHO"), rows), ""]
    locks = live_locks(con)
    lines.append("LOCKS:  " + (", ".join("%s -> %s (%s)" % (l["name"], l["holder"], ago(l["ts"]))
                                         for l in locks) if locks else "none"))
    lines.append("AGENTS: " + (", ".join("%s seen %s" % (n, ago(ts)) for n, ts in sorted(seen.items()))
                               or "none yet"))
    return "\n".join(lines)


def activity_lines(con, n):
    tasks = all_tasks(con)
    evs = con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (n,)).fetchall()[::-1]
    return [indented("[%s] %s" % (clock(e["ts"]), event_core(e, tasks))) for e in evs]


# ---------------------------------------------------------------- commands

def need_task(tasks, raw):
    tid = norm_id(raw)
    if tid not in tasks:
        raise Refuse("there is no task %s ('board status' lists them)" % tid)
    return tasks[tid]


def cmd_status(con, a, me):
    print(render_status(con))
    if a.recent:
        print("\nRECENT:")
        for line in activity_lines(con, a.recent):
            print("  " + line)


def cmd_show(con, a, me):
    tasks = all_tasks(con)
    t = need_task(tasks, a.id)
    blocks = [x["id"] for x in dependants(t["id"], tasks)]
    print('%s  "%s"' % (t["id"], t["title"]))
    print("  state:      %s" % state_of(t, tasks))
    print("  depends:    %s" % dep_label(t, tasks))
    print("  blocks:     %s" % (", ".join(blocks) or "nothing"))
    print("  files:      %s" % (", ".join(jl(t["files"])) or "-"))
    print("  who:        %s" % who_label(t, seen_map(con)))
    print("  created by: %s, %s" % (t["created_by"], ago(t["created_at"])))
    if t["note"]:
        print("  note:       %s" % t["note"])
    if t["result"]:
        print("  result:     %s" % t["result"])
    evs = con.execute("SELECT * FROM events WHERE task=? ORDER BY id DESC LIMIT 8", (t["id"],)).fetchall()[::-1]
    if evs:
        print("  history:")
        for e in evs:
            print(indented("    [%s] %s" % (clock(e["ts"]), event_core(e, tasks)), "        "))


def cmd_add(con, a, me):
    title = a.title.strip()
    if not title:
        raise Refuse("give the task a title")
    needs = parse_ids(a.needs)
    files = [norm_path(f) for f in (a.files or "").split(",") if f.strip()]
    with tx(con):
        tasks = all_tasks(con)
        for d in needs:
            if d not in tasks:
                raise Refuse("%s does not exist, so nothing can depend on it" % d)
        n = last_n(con) + 1
        tid = "T%d" % n
        status = "todo" if (me == "owner" or a.approved) else "proposed"
        con.execute("INSERT INTO tasks(id,n,title,note,needs,files,status,created_by,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    (tid, n, title, a.note or "", json.dumps(needs), json.dumps(files), status, me, time.time()))
        add_event(con, me, "add", tid, status=status)
    say("%s %s %s \"%s\"" % (me, "proposed" if status == "proposed" else "added", tid, title))
    print('ADDED %s [%s] "%s"' % (tid, status.upper(), title))
    print("  %s" % ("independent: can start right away once approved" if not needs
                    else "starts only after: " + ", ".join(needs)))
    if status == "proposed":
        print("  It stays PROPOSED until the owner approves it: board approve %s --as owner" % tid)


def cmd_approve(con, a, me):
    if me != "owner":
        raise Refuse("only the owner approves work. If the owner told you to, run it with --as owner.")
    with tx(con):
        tasks = all_tasks(con)
        for raw in a.ids:
            t = need_task(tasks, raw)
            if t["status"] != "proposed":
                print("  %s is not waiting for approval (it is %s)" % (t["id"], state_of(t, tasks)))
                continue
            con.execute("UPDATE tasks SET status='todo' WHERE id=?", (t["id"],))
            add_event(con, me, "approve", t["id"])
            say("owner approved %s \"%s\"" % (t["id"], t["title"]))
            print("APPROVED %s \"%s\"" % (t["id"], t["title"]))


def cmd_remove(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t["status"] not in ("todo", "proposed"):
            raise Refuse("%s is %s; only tasks nobody has started can be removed" % (t["id"], state_of(t, tasks)))
        if me != "owner" and not (t["status"] == "proposed" and t["created_by"] == me):
            raise Refuse("removing a task is owner-only (you may only take back a task you proposed yourself, "
                         "while it is still PROPOSED)")
        dep = dependants(t["id"], tasks)
        if dep:
            raise Refuse("%s still needs %s. Change that first: board needs %s ..."
                         % (", ".join(x["id"] for x in dep), t["id"], dep[0]["id"]))
        con.execute("DELETE FROM tasks WHERE id=?", (t["id"],))
        add_event(con, me, "remove", t["id"])
    say("%s removed %s" % (me, t["id"]))
    print("REMOVED %s" % t["id"])


def cmd_needs(con, a, me):
    new = [] if a.needs.strip().lower() in ("none", "-", "") else parse_ids(a.needs)
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t["status"] not in ("todo", "proposed"):
            raise Refuse("%s is already %s; its needs can no longer change" % (t["id"], state_of(t, tasks)))
        if me != "owner" and not (t["status"] == "proposed" and t["created_by"] == me):
            raise Refuse("changing what an approved task waits for is owner-only (you may only change the needs of a "
                         "task you proposed yourself, while it is still PROPOSED)")
        for d in new:
            if d not in tasks:
                raise Refuse("%s does not exist" % d)
            if reaches(d, t["id"], tasks):
                raise Refuse("that would make a loop: %s already depends on %s" % (d, t["id"]))
        con.execute("UPDATE tasks SET needs=? WHERE id=?", (json.dumps(new), t["id"]))
        add_event(con, me, "needs", t["id"])
    say("%s changed the needs of %s" % (me, t["id"]))
    print("%s now: %s" % (t["id"], "independent" if not new else "needs " + ", ".join(new)))


def cmd_next(con, a, me):
    tasks = all_tasks(con)
    mine = active_task(tasks, me)
    reviews = waiting_reviews(tasks, me)
    if reviews:
        print('TEST WAITING FOR YOU: ' + ', '.join('%s (written by %s)' % (x['id'], x['owner']) for x in reviews))
        if mine:
            print('  Finish your current task first, then: board test %s --as %s' % (reviews[0]['id'], me))
        else:
            print('  Testing comes before new work: board test %s --as %s' % (reviews[0]['id'], me))
    if mine:
        print('YOU ARE ALREADY ON %s: "%s"' % (mine["id"], mine["title"]))
        print('  Stay on it until it is done: board done %s --as %s --result "one line"' % (mine["id"], me))
        waiting = dependants(mine["id"], tasks)
        if waiting:
            print("  Waiting for you to finish: " + ", ".join(x["id"] for x in waiting))
        return
    ready = ready_list(tasks)
    free = [t for t in ready if not file_conflicts(t, tasks)]
    free_ids = {t["id"] for t in free}
    if free:
        print("READY FOR YOU, best first (tasks that unblock the most others come first):")
        for t in free:
            dep = dependants(t["id"], tasks)
            extra = ("   [unblocks %s]" % ", ".join(x["id"] for x in dep)) if dep else ""
            hf = handoff_from(t, tasks, me)
            if hf:
                extra += '   [handoff: skim the files of %s first]' % ', '.join(sorted({x['owner'] for x in hf}))
            print('  %s  %s  "%s"%s' % (t["id"], dep_label(t, tasks), t["title"], extra))
        print("Take one:  board claim %s --as %s     (or just: board claim --as %s)" % (free[0]["id"], me, me))
    else:
        print("NOTHING IS FREE FOR YOU RIGHT NOW.")
    for t in ready:
        if t["id"] not in free_ids:
            c = file_conflicts(t, tasks)[0]
            print("  skipped %s: it touches %s, which %s (%s) is working on" % (t["id"], c[2], c[0], c[1]))
    for t in tasks.values():
        if t["status"] == "todo" and unmet(t, tasks):
            print("  waiting %s: needs %s" % (t["id"], blockers_text(t, tasks)))
    prop = [t["id"] for t in tasks.values() if t["status"] == "proposed"]
    if prop:
        print("  awaiting owner approval: %s" % ", ".join(prop))
    if not free:
        print("Do not invent work outside the board. Tell the owner, or: board post \"...\" --as %s" % me)


def check_claimable(t, tasks, ignore_files, me, early=False):
    tid = t["id"]
    if t["status"] == "claimed":
        if t["owner"] == me:
            raise Refuse("%s is already yours" % tid)
        raise Refuse("%s was already taken by %s. Pick another: board next --as %s" % (tid, t["owner"], me))
    if t["status"] == "done":
        raise Refuse("%s is already done" % tid)
    if t['status'] in ('review', 'testing', 'passed'):
        raise Refuse('%s is already written and in %s. To test it: board test %s --as %s' % (tid, state_of(t, tasks).lower(), tid, me))
    if t["status"] == "proposed":
        raise Refuse("%s is only PROPOSED; the owner has not approved it yet" % tid)
    if t["status"] == "written":
        raise Refuse("%s is already written by %s; it waits for %s" % (tid, t["owner"], ", ".join(unmet(t, tasks))))
    un = unmet(t, tasks)
    if un and not early:
        raise Refuse("%s has to wait: it needs %s. Pick an independent task: board next --as %s"
                     % (tid, blockers_text(t, tasks), me))
    if not ignore_files:
        c = file_conflicts(t, tasks)
        if c:
            raise Refuse("%s touches %s, which %s (%s) is working on. Pick another task or wait."
                         % (tid, c[0][2], c[0][0], c[0][1]))


def cmd_claim(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        mine = active_task(tasks, me)
        if mine:
            raise Refuse("you are already on %s (\"%s\"). Finish it first: board done %s --as %s"
                         % (mine["id"], mine["title"], mine["id"], me))
        if a.id:
            t = need_task(tasks, a.id)
        else:
            waiting = waiting_reviews(tasks, me)
            if waiting:
                raise Refuse('a module is waiting for you to test it: board test %s --as %s   (testing comes before new work)' % (waiting[0]['id'], me))
            cands = pick_ready(tasks)
            if not cands:
                raise Refuse("nothing is ready to claim right now. 'board next --as %s' shows what is waiting." % me)
            t = cands[0]
        early = bool(REPLACE["early"] and REPLACE["early"](con, t, tasks))
        check_claimable(t, tasks, a.ignore_files, me, early)
        con.execute("UPDATE tasks SET status='claimed', owner=?, claimed_at=? WHERE id=?",
                    (me, time.time(), t["id"]))
        add_event(con, me, "claim", t["id"])
        waiting = [x["id"] for x in dependants(t["id"], tasks)]
    say("%s TOOK %s \"%s\"" % (me, t["id"], t["title"]))
    print('CLAIMED %s "%s" for %s.' % (t["id"], t["title"], me))
    print("  The other agents hear about it on their next board command.")
    if jl(t["files"]):
        print("  Files held by you: %s" % ", ".join(jl(t["files"])))
    if waiting:
        print("  Waiting for you: %s" % ", ".join(waiting))
    for line in handoff_block(t, tasks, me):
        print(line)
    print('  When finished: board done %s --as %s --result "one line" --changed file1,file2' % (t['id'], me))


def cmd_done(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t["status"] == "done":
            raise Refuse("%s is already done" % t["id"])
        if t['status'] == 'passed':
            if t['reviewer'] != me and not a.force:
                raise Refuse('%s passed its test and %s is pushing it, not you.' % (t['id'], t['reviewer']))
        elif t['status'] == 'claimed':
            if t['owner'] != me and not a.force:
                raise Refuse('%s belongs to %s, not you. Only the owner may finish it for them (--force).' % (t['id'], t['owner']))
            if REQUIRE_REVIEW and not a.no_review and not a.force:
                raise Refuse('%s must be tested by the other agent before it is pushed: board submit %s --as %s --result "..." --changed file1,file2 --how "how to test it"   (only a task that holds no files: board done %s --as %s --no-review)' % (t['id'], t['id'], me, t['id'], me))
        elif t['status'] in ('review', 'testing') and a.force:
            pass  # the owner finishes a module whose tester is gone
        else:
            raise Refuse('%s is %s, so it cannot be finished yet. Claim it, or wait for its test.' % (t['id'], state_of(t, tasks)))
        changed = [norm_path(f) for f in (a.changed or '').split(',') if f.strip()] or jl(t['changed']) or jl(t['files'])
        res = a.result or ''
        if t['status'] == 'passed' and t['result']:
            res = (t['result'] + ' | ' + res) if res else t['result']
        con.execute("UPDATE tasks SET status='done', done_at=?, result=?, changed=? WHERE id=?",
                    (time.time(), res, json.dumps(changed), t['id']))
        freed = con.execute("DELETE FROM locks WHERE holder=?", (me,)).rowcount
        after = all_tasks(con)
        unblocked = [x["id"] for x in dependants(t["id"], after)
                     if x["status"] == "todo" and not unmet(x, after)]
        add_event(con, me, "done", t["id"], result=a.result or "", unblocked=unblocked, changed=changed)
    say("%s FINISHED %s \"%s\"%s" % (me, t["id"], t["title"], " - unblocked " + ", ".join(unblocked) if unblocked else ""))
    print('DONE %s "%s".' % (t["id"], t["title"]))
    if changed:
        print('  Recorded for the next agent: %s' % ', '.join(changed))
    if unblocked:
        print("  Now unblocked for everyone: %s" % ", ".join(unblocked))
    if freed:
        print("  Your %d lock(s) were released." % freed)
    print("  Next: board next --as %s" % me)
    for fn in HOOKS["done"]:
        fn(con, me)


def cmd_release(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t['status'] in ('testing', 'passed'):
            if t['reviewer'] != me and not a.force:
                raise Refuse('%s is being tested by %s, not you. Only the owner should take it back from them (--force).' % (t['id'], t['reviewer']))
            was = t['reviewer']
            con.execute("UPDATE tasks SET status='review', reviewer=NULL, stage_at=? WHERE id=?", (time.time(), t['id']))
            add_event(con, me, 'release', t['id'], was=was, forced=(was != me))
            print('RELEASED %s - it waits for a tester again.' % t['id'])
            return
        if t["status"] not in ("claimed", "written"):
            raise Refuse("%s is not being worked on" % t["id"])
        if t["owner"] != me and not a.force:
            raise Refuse("%s belongs to %s. Only the owner should take it back from them (--force)."
                         % (t["id"], t["owner"]))
        was = t["owner"]
        con.execute("UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL WHERE id=?", (t["id"],))
        if was != me:
            con.execute("DELETE FROM locks WHERE holder=?", (was,))
        add_event(con, me, "release", t["id"], was=was, forced=(was != me))
    say("%s released %s \"%s\"" % (me, t["id"], t["title"]))
    print("RELEASED %s - it is open for anyone again." % t["id"])


def cmd_submit(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t['status'] != 'claimed':
            raise Refuse('%s is %s; only a module you are working on can be submitted' % (t['id'], state_of(t, tasks)))
        if t['owner'] != me and not a.force:
            raise Refuse('%s belongs to %s, not you' % (t['id'], t['owner']))
        files = [norm_path(f) for f in (a.changed or '').split(',') if f.strip()] or jl(t['files'])
        con.execute("UPDATE tasks SET status='review', result=?, changed=?, how=?, stage_at=? WHERE id=?",
                    (a.result or '', json.dumps(files), a.how or '', time.time(), t['id']))
        add_event(con, me, 'submit', t['id'], result=a.result or '', changed=files, how=a.how or '')
    say('%s SUBMITTED %s (%s) for testing' % (me, t['id'], t['title']))
    print('SUBMITTED %s (%s) for testing. The other agent hears about it on their next board command.' % (t['id'], t['title']))
    print('  Do not edit these files while they are being tested: %s' % ', '.join(files))
    print('  You are free now: board next --as %s' % me)


def cmd_test(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        mine = active_task(tasks, me)
        if mine:
            raise Refuse('you are still on %s. Finish it first (board submit / board done), then test.' % mine['id'])
        if a.id:
            t = need_task(tasks, a.id)
        else:
            waiting = waiting_reviews(tasks, me)
            if not waiting:
                raise Refuse('nothing is waiting for a test')
            t = waiting[0]
        if t['status'] != 'review':
            raise Refuse('%s is %s, not waiting for a test' % (t['id'], state_of(t, tasks)))
        if t['owner'] == me and not a.force:
            raise Refuse('you wrote %s; the other agent has to test it' % t['id'])
        con.execute("UPDATE tasks SET status='testing', reviewer=?, stage_at=? WHERE id=?", (me, time.time(), t['id']))
        add_event(con, me, 'test', t['id'])
    say('%s is TESTING %s (%s)' % (me, t['id'], t['title']))
    files = jl(t['changed']) or jl(t['files'])
    print('TESTING %s (%s), written by %s.' % (t['id'], t['title'], t['owner']))
    if t['note']:
        print('  What it should do: %s' % t['note'])
    if t['result']:
        print('  Their result note: %s' % t['result'])
    print('  Files: %s' % (', '.join(files) or '(none recorded)'))
    print('  How to test: %s' % (t['how'] or '(not given - run the checks CLAUDE.md names and read the files)'))
    print('  Read and run only. Do NOT edit these files.')
    print('  Then:  board pass %s --as %s     or     board fail %s --as %s --reason "what is wrong"' % (t['id'], me, t['id'], me))


def cmd_pass(con, a, me):
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t['status'] != 'testing':
            raise Refuse('%s is %s, not being tested' % (t['id'], state_of(t, tasks)))
        if t['reviewer'] != me and not a.force:
            raise Refuse('%s is being tested by %s, not you' % (t['id'], t['reviewer']))
        if getattr(a, 'missing', None) and a.missing(t):  # the owner may have changed a check since the pass began
            raise Refuse('; '.join(a.missing(t)))
        con.execute("UPDATE tasks SET status='passed', stage_at=? WHERE id=?", (time.time(), t['id']))
        add_event(con, me, 'pass', t['id'], note=a.note or '')
    say('%s PASSED %s (%s)' % (me, t['id'], t['title']))
    files = jl(t['changed']) or jl(t['files'])
    print('PASSED %s (%s). Push it now (rules: the README.md next to board.py):' % (t['id'], t['title']))
    print('  1. board lock git --as %s' % me)
    print('  2. git add ONLY these files: %s' % ' '.join(files))
    print('  3. plain one-line commit message (no Co-authored-by, no tool credit), git pull --rebase, git push')
    print('  4. board unlock git --as %s, then: board done %s --as %s --result "pushed <short hash>"' % (me, t['id'], me))


def cmd_fail(con, a, me):
    reason = (a.reason or '').strip()
    if not reason:
        raise Refuse('say what is wrong: --reason "..."')
    with tx(con):
        tasks = all_tasks(con)
        t = need_task(tasks, a.id)
        if t['status'] != 'testing':
            raise Refuse('%s is %s, not being tested' % (t['id'], state_of(t, tasks)))
        if t['reviewer'] != me and not a.force:
            raise Refuse('%s is being tested by %s, not you' % (t['id'], t['reviewer']))
        note = (t['note'] + '\n' if t['note'] else '') + '[failed testing by %s at %s] %s' % (me, clock(time.time()), reason)
        con.execute("UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL, reviewer=NULL, note=?, stage_at=? WHERE id=?",
                    (note, time.time(), t['id']))
        add_event(con, me, 'fail', t['id'], reason=reason, was=t['owner'])
    say('%s FAILED %s (%s): %s' % (me, t['id'], t['title'], reason))
    print('FAILED %s. It is back in the queue with your reason in its note; the author is pinged to fix it and submit again.' % t['id'])


def cmd_post(con, a, me):
    text = a.text.strip()
    if not text:
        raise Refuse("write a message")
    with tx(con):
        add_event(con, me, "msg", "", text=text)
    say("%s says: %s" % (me, text))
    print("Sent. The other agents see it on their next board command.")


def cmd_inbox(con, a, me):
    if not a.pings:
        print("No new messages.")


def cmd_lock(con, a, me):
    name = a.name.strip().lower()
    minutes = a.minutes or LOCK_MINUTES
    with tx(con):
        row = con.execute("SELECT * FROM locks WHERE name=?", (name,)).fetchone()
        if row and row["holder"] != me and row["until"] > time.time():
            raise Refuse("'%s' is held by %s (since %s, frees itself in %d min). Do something else and retry."
                         % (name, row["holder"], ago(row["ts"]), int((row["until"] - time.time()) // 60) + 1))
        con.execute("INSERT OR REPLACE INTO locks(name,holder,ts,until) VALUES(?,?,?,?)",
                    (name, me, time.time(), time.time() + minutes * 60))
    say("%s locked %s" % (me, name))
    print("LOCKED '%s' for %s (%d min). Release it when done: board unlock %s --as %s" % (name, me, minutes, name, me))


def cmd_unlock(con, a, me):
    name = a.name.strip().lower()
    with tx(con):
        row = con.execute("SELECT * FROM locks WHERE name=?", (name,)).fetchone()
        if not row or row["until"] <= time.time():
            print("'%s' was not locked." % name)
            return
        if row["holder"] != me and not a.force:
            raise Refuse("'%s' is held by %s, not you." % (name, row["holder"]))
        con.execute("DELETE FROM locks WHERE name=?", (name,))
    say("%s unlocked %s" % (me, name))
    print("UNLOCKED '%s'." % name)


def cmd_locks(con, a, me):
    locks = live_locks(con)
    if not locks:
        print("No locks held.")
    for l in locks:
        print("%s -> %s (since %s, frees in %d min)" % (l["name"], l["holder"], ago(l["ts"]),
                                                       int((l["until"] - time.time()) // 60) + 1))


def cmd_handoff(con, a, me):
    tasks = all_tasks(con)
    t = need_task(tasks, a.id)
    lines = handoff_block(t, tasks, me)
    if not lines:
        print('No handoff for %s: none of the tasks it needs was finished by another agent.' % t['id'])
    for line in lines:
        print(line)


def cmd_changes(con, a, me):
    # Names of board-tracked files modified recently. Reads no file contents, so it costs almost nothing.
    tasks = all_tasks(con)
    cutoff = time.time() - a.since * 60
    owners = {}
    for t in tasks.values():
        for f in jl(t['files']) + jl(t['changed']):
            p = norm_path(f)
            if p:
                owners.setdefault(p, set()).add(t['id'] + ((' ' + t['owner']) if t['owner'] else ''))
    rows = {}
    for p in owners:
        full = os.path.join(ROOT, p)
        paths = []
        if os.path.isdir(full):
            for dp, dn, fn in os.walk(full):
                dn[:] = [d for d in dn if d not in SKIP_DIRS]
                paths += [os.path.join(dp, f) for f in fn]
        elif os.path.isfile(full):
            paths = [full]
        for fp in paths:
            try:
                rows[os.path.relpath(fp, ROOT).replace(os.sep, '/')] = (os.path.getmtime(fp), p)
            except OSError:
                pass
    recent = sorted(((mt, rel, src) for rel, (mt, src) in rows.items() if mt >= cutoff), reverse=True)
    if not recent:
        print('No board-tracked file changed in the last %d min.' % a.since)
        return
    print('FILES CHANGED in the last %d min (only files named in board tasks; names only, read just what you need):' % a.since)
    for mt, rel, src in recent[:25]:
        print('  %-9s %s   (%s)' % (ago(mt), rel, ', '.join(sorted(owners[src]))))
    if len(recent) > 25:
        print('  ... and %d more' % (len(recent) - 25))


def cmd_watch(con, a, me):
    try:
        while True:
            sys.stdout.write("\033[2J\033[H")
            print(render_status(con))
            print("\nRECENT:")
            for line in activity_lines(con, 8):
                print("  " + line)
            print("\n(refreshes every %ds - Ctrl+C to stop)" % a.every)
            sys.stdout.flush()
            time.sleep(a.every)
    except KeyboardInterrupt:
        print()


def cmd_export(con, a, me):
    export_all(con)
    print("Wrote TASKS.md, board.html and state.json in %s" % OUT_DIR)


# ----------------------------------------------------------------- exports

CSS = """
:root{--bg:#f6f7f9;--fg:#1c2330;--card:#fff;--line:#dfe3ea;--mut:#667085}
@media (prefers-color-scheme: dark){:root{--bg:#10141b;--fg:#e6e9ef;--card:#181e28;--line:#2a3342;--mut:#98a2b3}}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}
h1{font-size:20px;margin:0 0 2px}
h2{font-size:13px;margin:22px 0 8px;color:var(--mut);text-transform:uppercase;letter-spacing:.05em}
.sub{color:var(--mut);font-size:13px;margin-bottom:14px}
.cards{display:flex;gap:10px;flex-wrap:wrap}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:210px}
.card b{display:block}.card small{color:var(--mut)}
.warn{color:#b42318;font-weight:600}
.wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line)}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--mut);text-transform:uppercase}
.badge{display:inline-block;padding:2px 8px;border-radius:99px;font-size:12px;font-weight:600;white-space:nowrap}
.in-progress{background:#dbeafe;color:#1d4ed8}.ready{background:#dcfce7;color:#15803d}
.waiting{background:#fef3c7;color:#b45309}.proposed{background:#e5e7eb;color:#4b5563}
.done{background:#e0f2e9;color:#4d7c5f}.in-review{background:#ede9fe;color:#6d28d9}.testing{background:#fae8ff;color:#a21caf}.passed{background:#ccfbf1;color:#0f766e}
.pill{font-size:12px;padding:1px 8px;border-radius:6px;border:1px solid var(--line);white-space:nowrap}
.free{color:#15803d}.dep{color:#b45309}
.note{color:var(--mut);font-size:12px}
tr.row-done td{opacity:.6}
ul{margin:0;padding-left:18px;color:var(--mut);font-size:13px}
"""


def write_atomic(path, text):
    """Write through a fresh, unpredictably named file in the same folder (created exclusively, so a link planted
    where the folder is writable by agents is never followed), then rename it over the target."""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            mode = os.stat(path).st_mode & 0o777
        except OSError:
            um = os.umask(0)
            os.umask(um)
            mode = 0o666 & ~um
        os.chmod(tmp, mode)  # mkstemp makes 0600; keep what a plain write would have given
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def md_cell(s):
    return str(s).replace("|", "/").replace("\n", " ")


def build_md(con):
    tasks = all_tasks(con)
    seen = seen_map(con)
    lines = ["<!-- AUTO-GENERATED by the board (board.py). Do not edit by hand: use the board command. -->",
             "# Task board", "",
             "_Updated %s %s. Live view: `board watch`, or docker logs dmaos._"
             % (clock(time.time()), TZ_NAME), ""]
    busy = [t for t in tasks.values() if t["status"] == "claimed"]
    lines.append("**Right now:** " + ("; ".join("%s is on %s" % (t["owner"], t["id"]) for t in busy)
                                      if busy else "nobody is working on a task."))
    lines += ["", "| ID | State | Task | Depends on | Who | Files |", "|---|---|---|---|---|---|"]
    for t in sorted_tasks(tasks):
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            t["id"], state_of(t, tasks), md_cell(t["title"]), dep_label(t, tasks),
            md_cell(who_label(t, seen)), md_cell(", ".join(jl(t["files"])) or "-")))
    locks = live_locks(con)
    lines += ["", "## Locks", ""]
    lines += ["- `%s` held by %s (%s)" % (l["name"], l["holder"], ago(l["ts"])) for l in locks] or ["- none"]
    lines += ["", "## Recent activity", ""]
    lines += ["- " + x for x in reversed(activity_lines(con, 15))] or ["- nothing yet"]
    return "\n".join(lines) + "\n"


def build_html(con):
    esc = html.escape
    tasks = all_tasks(con)
    seen = seen_map(con)
    o = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>"
         "<meta name='viewport' content='width=device-width,initial-scale=1'>"
         "<meta http-equiv='refresh' content='5'><title>Task board</title><style>%s</style></head><body>" % CSS,
         "<h1>Task board</h1><div class='sub'>Updated %s %s. This page reloads itself every 5 seconds and "
         "changes whenever an agent runs a board command.</div>" % (clock(time.time()), TZ_NAME),
         "<h2>Who is doing what</h2><div class='cards'>"]
    names = sorted(set(seen) | {t["owner"] for t in tasks.values() if t["status"] == "claimed" and t["owner"]})
    if not names:
        o.append("<div class='note'>No agent has used the board yet.</div>")
    for n in names:
        t = active_task(tasks, n)
        last = seen.get(n)
        stuck = bool(t and last and time.time() - last > SILENT_MINUTES * 60)
        if t:
            body = "<b>%s &middot; %s</b><small>%s &middot; started %s</small>" % (
                esc(n), esc(t["id"] + " " + t["title"]), esc(dep_label(t, tasks)), esc(ago(t["claimed_at"])))
        else:
            body = "<b>%s &middot; idle</b><small>no task right now</small>" % esc(n)
        body += "<small%s>last seen %s%s</small>" % (
            " class='warn'" if stuck else "", esc(ago(last)), " - may be stuck or out of usage" if stuck else "")
        o.append("<div class='card'>%s</div>" % body)
    o.append("</div><h2>Tasks</h2><div class='wrap'><table><tr><th>ID</th><th>State</th><th>Task</th>"
             "<th>Depends on</th><th>Who</th></tr>")
    if not tasks:
        o.append("<tr><td colspan='5' class='note'>No tasks yet.</td></tr>")
    for t in sorted_tasks(tasks):
        st = state_of(t, tasks)
        dep = dep_label(t, tasks)
        blocks = [x["id"] for x in dependants(t["id"], tasks)]
        sub = []
        if t["note"]:
            sub.append(esc(t["note"]))
        if jl(t["files"]):
            sub.append("files: " + esc(", ".join(jl(t["files"]))))
        if blocks:
            sub.append("unblocks " + esc(", ".join(blocks)))
        if t["result"]:
            sub.append("result: " + esc(t["result"]))
        o.append("<tr%s><td>%s</td><td><span class='badge %s'>%s</span></td><td>%s<div class='note'>%s</div></td>"
                 "<td><span class='pill %s'>%s</span></td><td>%s</td></tr>" % (
                     " class='row-done'" if st == "DONE" else "", esc(t["id"]), st.lower().replace(" ", "-"), st,
                     esc(t["title"]), " &middot; ".join(sub), "free" if dep == "independent" else "dep",
                     esc(dep), esc(who_label(t, seen))))
    o.append("</table></div><h2>Locks</h2>")
    locks = live_locks(con)
    o.append("<ul>%s</ul>" % ("".join("<li>%s held by %s (%s)</li>" % (esc(l["name"]), esc(l["holder"]), esc(ago(l["ts"])))
                                       for l in locks) or "<li>none</li>"))
    o.append("<h2>Recent activity</h2><ul>%s</ul></body></html>" % (
        "".join("<li>%s</li>" % esc(x) for x in reversed(activity_lines(con, 20))) or "<li>nothing yet</li>"))
    return "".join(o)


def dump_state(con):
    d = {
        "saved_at": time.time(),
        "tasks": [dict(r) for r in con.execute("SELECT * FROM tasks ORDER BY n")],
        "agents": [dict(r) for r in con.execute("SELECT * FROM agents")],
        "events": [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 300")][::-1],
    }
    for fn in HOOKS["saved_state"]:
        d = fn(d)
    return d


def export_all(con):
    os.makedirs(OUT_DIR, exist_ok=True)
    write_atomic(os.path.join(OUT_DIR, "TASKS.md"), build_md(con))
    write_atomic(os.path.join(OUT_DIR, "board.html"), build_html(con))
    write_atomic(state_path(), json.dumps(dump_state(con), indent=1))


# -------------------------------------------------------------------- main

GUIDE = """\
QUICK GUIDE FOR AGENTS (always say who you are with --as A1 / --as A2)
  board status --as A1              the board, plus news from the other agents
  board next --as A1                what should I do now?
  board claim T3 --as A1            take a task   (or: board claim --as A1  = the best free one)
  board submit T3 --as A1 --result "what you added" --how "how to test"    module finished: asks the other agent to test it
  board test T3 --as A2             take a module that waits for a test (comes before new work)
  board pass T3 --as A2             it works: push it, then: board done T3 --as A2
  board fail T3 --as A2 --reason "what is wrong"                          back to the queue
  board done T3 --as A1 --no-review --result "what changed"               only for tasks that hold no files
  board lock git --as A1            before a shared resource: git, port-3000, pytest ...
  board unlock git --as A1
  board post "question" --as A1     message the other agents
  board add "title" --needs T1 --files app/page.tsx --as A1     propose a new task
OWNER
  board approve T5 --as owner       let a proposed task start
  board watch                       live view
"""


class HintParser(argparse.ArgumentParser):
    """A wrong command prints one error line and where the command lists are, not the whole usage dump.
    Subparsers inherit this class, so every board command gets it."""

    def error(self, message):
        import board_help
        sys.stderr.write(board_help.wrong_command(self.prog, message))
        self.exit(2)


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--as", dest="agent", default=os.environ.get("BOARD_AGENT"),
                        help="who you are: A1, A2 or owner")
    p = HintParser(prog="board", description="Shared task board for agents.",
                                epilog=GUIDE, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")

    def cmd(name, fn, help_):
        sp = sub.add_parser(name, parents=[common], help=help_)
        sp.set_defaults(fn=fn)
        return sp

    sp = cmd("status", cmd_status, "show the board")
    sp.add_argument("--recent", type=int, default=0, help="also show the last N events")
    cmd("show", cmd_show, "details of one task").add_argument("id")
    cmd("next", cmd_next, "what can I do now?")
    sp = cmd("claim", cmd_claim, "take a task")
    sp.add_argument("id", nargs="?")
    sp.add_argument("--ignore-files", action="store_true", help="owner-approved only")
    sp = cmd("done", cmd_done, "finish your task")
    sp.add_argument("id")
    sp.add_argument("--result", default="")
    sp.add_argument('--changed', default='', help='files you changed (comma list); default: the task files')
    sp.add_argument('--no-review', action='store_true', help='only for tasks that hold no files')
    sp.add_argument("--force", action="store_true", help="owner-approved only")
    sp = cmd("release", cmd_release, "give a task back")
    sp.add_argument("id")
    sp.add_argument("--force", action="store_true", help="owner-approved only")
    sp = cmd("add", cmd_add, "add or propose a task")
    sp.add_argument("title")
    sp.add_argument("--needs", default="", help="comma list of task ids this one waits for")
    sp.add_argument("--files", default="", help="comma list of files/folders it touches")
    sp.add_argument("--note", default="")
    sp.add_argument("--approved", action="store_true", help="skip approval (only if the owner said so)")
    cmd("approve", cmd_approve, "owner approves proposed tasks").add_argument("ids", nargs="+")
    cmd("remove", cmd_remove, "remove a task nobody started").add_argument("id")
    sp = cmd("needs", cmd_needs, "change what a task waits for")
    sp.add_argument("id")
    sp.add_argument("needs", help="T1,T2 or none")
    cmd("post", cmd_post, "message the other agents").add_argument("text")
    cmd("inbox", cmd_inbox, "show new messages")
    sp = cmd("lock", cmd_lock, "lock a shared resource")
    sp.add_argument("name")
    sp.add_argument("--minutes", type=int, default=0)
    sp = cmd("unlock", cmd_unlock, "release a lock")
    sp.add_argument("name")
    sp.add_argument("--force", action="store_true")
    cmd("locks", cmd_locks, "list locks")
    sp = cmd('submit', cmd_submit, 'finish a module and ask the other agent to test it')
    sp.add_argument('id')
    sp.add_argument('--result', default='')
    sp.add_argument('--changed', default='')
    sp.add_argument('--how', default='', help='how to test it: commands to run, page to open')
    sp.add_argument('--force', action='store_true', help='owner-approved only')
    sp = cmd('test', cmd_test, 'take a module that waits for a test')
    sp.add_argument('id', nargs='?')
    sp.add_argument('--force', action='store_true', help='owner-approved only')
    sp = cmd('pass', cmd_pass, 'it works: now push it')
    sp.add_argument('id')
    sp.add_argument('--note', default='')
    sp.add_argument('--force', action='store_true', help='owner-approved only')
    sp = cmd('fail', cmd_fail, 'it does not work: send it back to the queue')
    sp.add_argument('id')
    sp.add_argument('--reason', default='')
    sp.add_argument('--force', action='store_true', help='owner-approved only')
    cmd('handoff', cmd_handoff, 'what the earlier agent wrote for a task you depend on').add_argument('id')
    cmd('changes', cmd_changes, 'board-tracked files modified recently (names only)').add_argument('--since', type=int, default=60, help='minutes')
    cmd("watch", cmd_watch, "live view for the owner").add_argument("--every", type=int, default=2)
    cmd("export", cmd_export, "rewrite TASKS.md, board.html, state.json")
    ext().register(sub, cmd)
    return p


def main():
    parser = build_parser()
    a = parser.parse_args()
    ext().usage_start()
    if not a.cmd:
        parser.print_help()
        return 0
    me = ext().who(a)
    if a.cmd in AGENT_CMDS and not me:
        print("REFUSED: say who you are with --as NAME (A1, A2 or owner), e.g.  board %s ... --as A1" % a.cmd)
        return 1
    con = connect()
    pings = []
    if me:
        con.execute("INSERT INTO agents(name,last_seen,last_event) VALUES(?,?,"
                    "(SELECT COALESCE(MAX(id),0) FROM events)) "
                    "ON CONFLICT(name) DO UPDATE SET last_seen=excluded.last_seen", (me, time.time()))
        ext().sweep(con, me)
        pings = collect_pings(con, me)
    else:
        ext().sweep(con, None)
    if pings:
        tasks = all_tasks(con)
        print("== NEW SINCE YOUR LAST CHECK ==")
        for ev in pings:
            print("  " + ping_text(ev, tasks, me))
        print()
    a.pings = len(pings)
    code = 0
    try:
        a.fn(con, a, me)
    except Refuse as e:
        print("REFUSED: %s" % e)
        code = 1
    if a.cmd not in ("watch", "export"):
        flush_log()
        try:
            export_all(con)
            ext().export_dashboard(con)
        except Exception as e:  # the board still worked; only the copies failed
            print("(note: could not write the exported files: %s)" % e, file=sys.stderr)
    ext().usage_end(con, a, me, code)
    return code


if __name__ == "__main__":
    sys.exit(main())
