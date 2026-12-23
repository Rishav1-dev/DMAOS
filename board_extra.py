"""board_extra - features layered on top of board.py.  MIT License (see LICENSE).

  * inactivity takeover: a claimed task with no file change and no board command for
    10 minutes becomes INCOMPLETE and open; whoever finishes it adds an end-of-file comment
  * auto-next: after done / submit / fail the board hands the agent its next task
  * diffs: the board snapshots a task's files at claim time and stores the diff itself
  * commit guard: the git hook refuses commits that do not follow the board
  * sub-agent friendly names (A1, A1.1, A1.2 ...) and a ready-made worker prompt
"""
import argparse
import difflib
import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time

core = None  # the running board module; board.py sets this

INACTIVE_MINUTES = float(os.environ.get("BOARD_INACTIVE_MINUTES", "10"))
AUTO_NEXT = os.environ.get("BOARD_AUTO_NEXT", "1") != "0"
MAX_FILE_BYTES = 400 * 1024
MAX_FILES = 300
MAX_DIFF_CHARS = 400 * 1024
# Never snapshot, diff, display or edit these: they may hold secrets.
SENSITIVE = (".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*",
             "*secret*", "*credentials*", "*.keystore")
DEFAULT_IGNORE = (".git",)  # generated files of the board itself
COMMENT = {".py": ("# ", ""), ".sh": ("# ", ""), ".ps1": ("# ", ""), ".rb": ("# ", ""), ".yml": ("# ", ""),
           ".yaml": ("# ", ""), ".toml": ("# ", ""), ".js": ("// ", ""), ".jsx": ("// ", ""), ".ts": ("// ", ""),
           ".tsx": ("// ", ""), ".mjs": ("// ", ""), ".cjs": ("// ", ""), ".java": ("// ", ""), ".c": ("// ", ""),
           ".h": ("// ", ""), ".cpp": ("// ", ""), ".cs": ("// ", ""), ".go": ("// ", ""), ".rs": ("// ", ""),
           ".swift": ("// ", ""), ".kt": ("// ", ""), ".php": ("// ", ""), ".scss": ("// ", ""),
           ".css": ("/* ", " */"), ".html": ("<!-- ", " -->"), ".md": ("<!-- ", " -->"), ".xml": ("<!-- ", " -->"),
           ".svg": ("<!-- ", " -->"), ".vue": ("<!-- ", " -->"), ".svelte": ("<!-- ", " -->"),
           ".sql": ("-- ", ""), ".lua": ("-- ", "")}  # json and unknown types cannot carry a comment: skipped


_V3 = []


def v3():
    """board_v3 (plan steps 2 to 6) and board_identity, loaded on first use."""
    if not _V3:
        import board_identity
        import board_v3
        board_identity.core = core
        board_v3.connect(core, sys.modules[__name__], board_identity)
        _V3.append(board_v3)
    return _V3[0]


def who(a):
    return v3().who(a)


def load_state(path):
    return v3().load_state(path)


def config():
    try:
        with open(os.path.join(core.HERE, "board.config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ schema

def migrate(con):
    con.executescript("""
CREATE TABLE IF NOT EXISTS snapshots(task TEXT, path TEXT, content TEXT, sha TEXT, PRIMARY KEY(task, path));
CREATE TABLE IF NOT EXISTS diffs(task TEXT, path TEXT, kind TEXT, added INTEGER, removed INTEGER,
                                 diff TEXT, stage TEXT, at REAL, PRIMARY KEY(task, path));
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, agent TEXT, task TEXT, cmd TEXT,
                                 in_chars INTEGER, out_chars INTEGER, ms INTEGER, refused INTEGER);
""")
    have = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    for col, ddl in (("prev_owner", "TEXT"), ("partial", "TEXT DEFAULT '[]'"), ("incomplete_at", "REAL")):
        if col not in have:
            try:
                con.execute("ALTER TABLE tasks ADD COLUMN %s %s" % (col, ddl))
            except sqlite3.OperationalError:
                pass  # another process added it a moment ago
    v3().migrate(con)


# ------------------------------------------------------------ file helpers

def sensitive(path):
    name = os.path.basename(path).lower()
    return any(fnmatch.fnmatch(name, pat) for pat in SENSITIVE)


def tracked_files(paths, limit=MAX_FILES):
    """Expand declared files and folders to relative file paths (declared files need not exist yet)."""
    out, seen = [], set()
    for raw in paths:
        p = core.norm_path(raw)
        if not p or p in seen:
            continue
        full = os.path.join(core.ROOT, p)
        if os.path.isdir(full):
            for dp, dn, fn in os.walk(full):
                dn[:] = [d for d in dn if d not in core.SKIP_DIRS]
                for f in sorted(fn):
                    rel = os.path.relpath(os.path.join(dp, f), core.ROOT).replace(os.sep, "/")
                    if rel not in seen:
                        seen.add(rel)
                        out.append(rel)
                    if len(out) >= limit:
                        return out
        else:
            seen.add(p)
            out.append(p)
    return out


def mtime(rel):
    try:
        return os.path.getmtime(os.path.join(core.ROOT, rel))
    except OSError:
        return 0


def read_text(full):
    """(text, None) or (None, reason). Line endings are normalised so CRLF edits do not show as changes.
    The one place the board reads a file an agent named: a path whose real location (symlinks resolved) is outside
    the project, or is a secret-looking file, is never read, whatever the link or the declared name looks like."""
    try:
        real = os.path.realpath(full)
        root = os.path.realpath(core.ROOT)
        if not real.startswith(root.rstrip(os.sep) + os.sep) or sensitive(real):
            return None, "unreadable"
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None, "unreadable"
            if st.st_size > MAX_FILE_BYTES:
                return None, "large"
            data = f.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None, "unreadable"
    if len(data) > MAX_FILE_BYTES:
        return None, "large"
    if b"\0" in data:
        return None, "binary"
    return data.decode("utf-8", "replace").replace("\r\n", "\n"), None


def task_activity(t, seen):
    """Latest sign of life of a claimed task: claim time, newest file change, or a board command by its owner."""
    files = tracked_files(core.jl(t["files"]) + core.jl(t["changed"]))
    newest = max([mtime(f) for f in files] or [0])
    return max(t["claimed_at"] or 0, newest, seen.get(t["owner"]) or 0), files


# ------------------------------------------------------------------- sweep

def sweep(con, me):
    """Open tasks whose agent went quiet. Runs at the start of every board command and every 30 s in `board serve`."""
    for fn in core.HOOKS["sweep"]:
        fn(con)
    if any(fn(con, me) for fn in core.HOOKS["skip_sweep"]):
        return []
    limit = INACTIVE_MINUTES * 60
    now = time.time()
    tasks = core.all_tasks(con)
    seen = core.seen_map(con)
    opened = []
    # An agent holding several tasks (batch work per module) is alive if ANY of them shows activity: it may write one
    # task's files for a long time before touching the next. A silent agent still loses all of them after the limit.
    alive_at = {}
    for t in tasks.values():
        if t["status"] == "claimed" and t["owner"]:
            alive_at[t["owner"]] = max(alive_at.get(t["owner"], 0), task_activity(t, seen)[0])
    for t in list(tasks.values()):
        if t["status"] == "claimed" and t["owner"] and t["owner"] not in ("owner", me):
            activity, files = task_activity(t, seen)
            activity = max(activity, alive_at.get(t["owner"], 0))
            if now - activity <= limit:
                continue
            started = t["claimed_at"] or 0
            partial = sorted(set(core.jl(t["partial"])) |
                             {f for f in files if mtime(f) >= started and os.path.isfile(os.path.join(core.ROOT, f))})
            with core.tx(con):
                cur = con.execute("SELECT status, owner FROM tasks WHERE id=?", (t["id"],)).fetchone()
                if not cur or cur["status"] != "claimed" or cur["owner"] != t["owner"]:
                    continue
                con.execute("UPDATE tasks SET status='incomplete', prev_owner=?, owner=NULL, claimed_at=NULL,"
                            " partial=?, incomplete_at=? WHERE id=?", (t["owner"], json.dumps(partial), now, t["id"]))
                con.execute("DELETE FROM locks WHERE holder=?", (t["owner"],))
                core.add_event(con, "board", "incomplete", t["id"], was=t["owner"],
                               idle_min=round((now - activity) / 60, 1), partial=partial[:20])
            core.say('board opened %s "%s": %s was inactive' % (t["id"], t["title"], t["owner"]))
            opened.append(t["id"])
        elif t["status"] == "testing" and t["reviewer"] and t["reviewer"] not in ("owner", me):
            last = max(seen.get(t["reviewer"]) or 0, t["stage_at"] or 0)
            if now - last <= limit:
                continue
            with core.tx(con):
                cur = con.execute("SELECT status, reviewer FROM tasks WHERE id=?", (t["id"],)).fetchone()
                if not cur or cur["status"] != "testing" or cur["reviewer"] != t["reviewer"]:
                    continue
                con.execute("UPDATE tasks SET status='review', reviewer=NULL, stage_at=? WHERE id=?", (now, t["id"]))
                con.execute("DELETE FROM locks WHERE holder=?", (t["reviewer"],))
                core.add_event(con, "board", "test_abandoned", t["id"], was=t["reviewer"],
                               idle_min=round((now - last) / 60, 1))
            core.say('board put %s back in the test queue: %s was inactive' % (t["id"], t["reviewer"]))
            opened.append(t["id"])
    return opened


def event_text(ev, tasks, d):
    k = ev["kind"]
    t = tasks.get(ev["task"])
    title = (' "%s"' % t["title"]) if t else ""
    if k == "incomplete":
        s = "board opened %s%s: %s was inactive for %s min, so the task is open for takeover" % (
            ev["task"], title, d.get("was"), d.get("idle_min"))
        if d.get("partial"):
            s += "; partly written: " + ", ".join(d["partial"][:5])
        return s
    if k == "agent_joined":
        tool = d.get("tool") or "agent"
        if d.get("how") == "resume":
            return "%s came back (%s) and continues its claimed work" % (d.get("agent"), tool)
        return "%s joined (%s)%s" % (d.get("agent"), tool, ", a new agent" if d.get("how") == "new" else "")
    if k == "test_abandoned":
        return "board put %s%s back in the test queue: %s was inactive for %s min" % (
            ev["task"], title, d.get("was"), d.get("idle_min"))
    return None


def ping_hint(ev, tasks, me, mine):
    k = ev["kind"]
    if k == "incomplete":
        if mine:
            return " Take it over after your current task %s." % mine["id"]
        return " It is open: board claim %s --as %s" % (ev["task"], me)
    if k == "test_abandoned":
        return "" if mine else " Test it: board test %s --as %s" % (ev["task"], me)
    return ""


# ---------------------------------------------------------------- takeover

def comment_for(path):
    return COMMENT.get(os.path.splitext(path)[1].lower())


def marker_re(tid, me, prev):
    return re.compile(r"board-takeover:\s*%s completed by %s while %s was away" % (
        re.escape(tid), re.escape(me), re.escape(prev)))


def takeover_files(t):
    out = []
    for p in core.jl(t["partial"]):
        full = os.path.join(core.ROOT, p)
        if os.path.isfile(full) and not sensitive(p) and comment_for(p):
            text, _ = read_text(full)
            if text is not None:
                out.append((p, text))
    return out


def require_takeover(t, me):
    prev = t["prev_owner"]
    if not prev or prev == me:
        return
    missing = [p for p, text in takeover_files(t) if not marker_re(t["id"], me, prev).search(text[-1500:])]
    if missing:
        raise core.Refuse("you took %s over from %s, so every file they started needs an end-of-file comment saying "
                          "you finished it. Missing in: %s. Run: board takeover-note %s --as %s"
                          % (t["id"], prev, ", ".join(missing), t["id"], me))


def auto_takeover(con, t, me):
    """At submit the board writes the takeover comment itself (it used to refuse and ask for board takeover-note)."""
    prev = t["prev_owner"]
    if prev and prev != me and any(not marker_re(t["id"], me, prev).search(text[-1500:]) for _, text in takeover_files(t)):
        cmd_takeover_note(con, argparse.Namespace(id=t["id"]), me)


def clear_takeover(con, tid):
    con.execute("UPDATE tasks SET prev_owner=NULL, partial='[]', incomplete_at=NULL WHERE id=?", (tid,))


def cmd_takeover_note(con, a, me):
    tasks = core.all_tasks(con)
    t = core.need_task(tasks, a.id)
    if t["status"] != "claimed" or t["owner"] != me:
        raise core.Refuse("%s is not your running task" % t["id"])
    prev = t["prev_owner"]
    if not prev or prev == me:
        print("Nothing to do: nobody left unfinished work on %s." % t["id"])
        return
    line = "board-takeover: %s completed by %s while %s was away (%s)" % (t["id"], me, prev, core.clock(time.time()))
    wrote, kept, skipped = [], [], []
    for p in core.jl(t["partial"]):
        full = os.path.join(core.ROOT, p)
        if not os.path.isfile(full) or sensitive(p) or not comment_for(p):
            skipped.append(p)
            continue
        text, _ = read_text(full)
        if text is None:
            skipped.append(p)
        elif marker_re(t["id"], me, prev).search(text[-1500:]):
            kept.append(p)
        else:
            pre, suf = comment_for(p)
            with open(full, "ab") as f:
                f.write((b"" if text.endswith("\n") or not text else b"\n") + (pre + line + suf + "\n").encode("utf-8"))
            wrote.append(p)
    print("TAKEOVER NOTE for %s (you finished work %s left)." % (t["id"], prev))
    if wrote:
        print("  Added at the end of: %s" % ", ".join(wrote))
    if kept:
        print("  Already present in: %s" % ", ".join(kept))
    if skipped:
        print("  Skipped (cannot carry a comment, binary, secret or missing): %s" % ", ".join(skipped))
    print("  Do not edit those files again after this, or run this command once more.")


def print_takeover(t, me):
    prev = t["prev_owner"]
    if not prev or prev == me:
        return
    partial = core.jl(t["partial"])
    print("  TAKEOVER: %s was left unfinished by %s (inactive)." % (t["id"], prev))
    print("    Partly written files: %s" % (", ".join(partial) or "(none found)"))
    print("    Read them first and finish the work; do not start over.")
    print("    When you submit, the board adds the required end-of-file comment to those files itself.")


# --------------------------------------------------------- snapshots, diffs

def snapshot_task(con, t):
    """Remember the starting content of the task's files, once. Diffs are computed against this."""
    if con.execute("SELECT 1 FROM snapshots WHERE task=? LIMIT 1", (t["id"],)).fetchone():
        return
    rows = [(t["id"], "", "", "")]  # marker row: snapshot taken even if the files do not exist yet
    for p in tracked_files(core.jl(t["files"])):
        full = os.path.join(core.ROOT, p)
        if sensitive(p) or not os.path.isfile(full):
            continue
        text, _ = read_text(full)
        if text is not None:
            rows.append((t["id"], p, text, hashlib.sha1(text.encode("utf-8")).hexdigest()))
    with core.tx(con):
        con.executemany("INSERT OR REPLACE INTO snapshots(task,path,content,sha) VALUES(?,?,?,?)", rows)


def undeclared_since(since, tracked, limit=40):
    cfg = config()
    own = os.path.relpath(core.HERE, core.ROOT).replace(os.sep, "/")  # wherever the board itself lives
    outd = os.path.relpath(core.OUT_DIR, core.ROOT).replace(os.sep, "/")  # and its own output (dashboard, state)
    mine = [x for x in (own, outd) if x != "." and not x.startswith("..")]
    skip = [core.norm_path(x) for x in list(DEFAULT_IGNORE) + mine + cfg.get("ignore", []) + cfg.get("always_allow", [])]
    out = []
    for dp, dn, fn in os.walk(core.ROOT):
        dn[:] = [d for d in dn if d not in core.SKIP_DIRS and not d.startswith(".venv") and d != "venv"]
        for f in fn:
            rel = os.path.relpath(os.path.join(dp, f), core.ROOT).replace(os.sep, "/")
            if rel in tracked or sensitive(rel) or any(core.overlap(rel, s) for s in skip if s):
                continue
            if mtime(rel) >= since:
                out.append(rel)
                if len(out) >= limit:
                    return out
    return out


def file_diffs(con, t):
    """The task's files against its claim-time snapshot: (paths looked at, [(path, kind, added, removed, diff)]).
    Nothing is stored: capture_diffs stores it at submit, the dashboard shows it live while the task runs."""
    tid = t["id"]
    snaps = {r["path"]: r["content"] for r in con.execute("SELECT path, content FROM snapshots WHERE task=?", (tid,))
             if r["path"]}
    declared = core.jl(t["files"])
    paths = sorted(set(snaps) | set(tracked_files(declared + core.jl(t["changed"]))))
    out = []
    for p in paths:
        full = os.path.join(core.ROOT, p)
        base = snaps.get(p)
        exists = os.path.isfile(full)
        if sensitive(p):
            if exists and mtime(p) >= (t["claimed_at"] or 0):
                out.append((p, "withheld", 0, 0, "(sensitive file: content is never stored or shown)"))
            continue
        if not exists:
            if base is None:
                continue
            cur, kind = "", "deleted"
        else:
            cur, why = read_text(full)
            if cur is None:
                if mtime(p) >= (t["claimed_at"] or 0):
                    out.append((p, "binary", 0, 0, "(%s file: no text diff)" % why))
                continue
            kind = "added" if base is None else "modified"
        if base is not None and base == cur:
            continue
        diff = "".join(difflib.unified_diff((base or "").splitlines(True), cur.splitlines(True),
                                            "a/" + p, "b/" + p, n=3))
        if not diff:
            continue
        if len(diff) > MAX_DIFF_CHARS:
            diff = diff[:MAX_DIFF_CHARS] + "\n... diff truncated ...\n"
        add = sum(1 for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        rem = sum(1 for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        out.append((p, kind, add, rem, diff))
    return paths, out


def declared_anywhere(con):
    """Every file some task on the board declared (its changes belong to that task, never to another one)."""
    out = set()
    for r in con.execute("SELECT files FROM tasks"):
        out.update(tracked_files(core.jl(r["files"])))
    return out


def capture_diffs(con, t, stage):
    """Diff the task's files against the claim-time snapshot and store the result. Returns the changed paths."""
    tid = t["id"]
    paths, found = file_diffs(con, t)
    now = time.time()
    rows = [(tid, p, kind, add, rem, diff, stage, now) for p, kind, add, rem, diff in found]
    changed = [p for p, _, _, _, _ in found]
    tracked = set(paths) | declared_anywhere(con)  # another task's file is that task's business, not this one's
    for r in con.execute("SELECT detail FROM events WHERE kind='main_news' AND ts>=?", (t["claimed_at"] or 0,)):
        tracked.update(x for names in json.loads(r["detail"]).values() for x in names)  # came from GitHub
    for p in undeclared_since(t["claimed_at"] or time.time(), tracked):
        rows.append((tid, p, "undeclared", 0, 0, "(changed while this task ran; no task declared it)", stage, now))
    with core.tx(con):
        con.execute("DELETE FROM diffs WHERE task=?", (tid,))
        con.executemany("INSERT INTO diffs(task,path,kind,added,removed,diff,stage,at) VALUES(?,?,?,?,?,?,?,?)", rows)
    return changed


# ----------------------------------------------------------------- auto-next

def after_claim(con, me):
    """Right after a claim: remember the files' starting content (for diffs) and explain a takeover."""
    mine = core.active_task(core.all_tasks(con), me)
    if mine and mine["status"] == "claimed":
        snapshot_task(con, mine)
        print_takeover(mine, me)
    for fn in core.HOOKS["after_claim"]:
        fn(con, me)


def auto_pick(con, me, waiting_rev, incomplete, ready):
    """Start the best next piece of work: a test, then an abandoned task, then a free task."""
    for t in waiting_rev[:1]:
        try:
            print()
            core.cmd_test(con, argparse.Namespace(id=t["id"], force=False), me)
            return t["id"], "test"
        except core.Refuse as e:
            print("(could not start the test of %s: %s)" % (t["id"], e))
    for kind, group in (("takeover", incomplete), ("work", ready)):
        for t in group:
            try:
                print()
                core.cmd_claim(con, argparse.Namespace(id=t["id"], ignore_files=False), me)
                after_claim(con, me)
                return t["id"], kind
            except core.Refuse as e:
                print("(could not claim %s: %s)" % (t["id"], e))
    return None


def chain(con, me):
    """After a task is finished the agent gets the free tasks and, by default, the next one already claimed."""
    if core.REPLACE["chain"]:
        return core.REPLACE["chain"](con, me)
    if not me or me == "owner":
        return
    tasks = core.all_tasks(con)
    if core.active_task(tasks, me):
        return
    ready = core.pick_ready(tasks)
    waiting_rev = core.waiting_reviews(tasks, me)
    incomplete = sorted([t for t in tasks.values() if t["status"] == "incomplete"],
                        key=lambda t: t["incomplete_at"] or 0)
    blocked = [t for t in tasks.values() if t["status"] == "todo" and core.unmet(t, tasks)]
    print()
    print("== WHAT NEXT ==")
    print("Free tasks (not taken, not waiting on anything): %s" % (", ".join(t["id"] for t in ready) or "none"))
    if incomplete:
        print("Open after an inactive agent: %s" % ", ".join(t["id"] for t in incomplete))
    if waiting_rev:
        print("Waiting for a tester: %s" % ", ".join(t["id"] for t in waiting_rev))
    if blocked:
        print("Waiting on other tasks: %s" % ", ".join(
            "%s (needs %s)" % (t["id"], ", ".join(core.unmet(t, tasks))) for t in blocked))
    if not AUTO_NEXT:
        print("Auto-next is off. Next: board next --as %s" % me)
        return
    picked = auto_pick(con, me, waiting_rev, incomplete, ready)
    print()
    if not picked:
        print("NOTHING LEFT FOR YOU. Tell the owner one line only (for example: 'T1 done, nothing else is free') and stop.")
    elif picked[1] == "test":
        print("CONTINUE: you are now testing %s. Do not stop to ask the owner. Run the checks, then board pass or board fail."
              % picked[0])
    else:
        print("CONTINUE: you are now on %s. Do not stop to ask the owner. Work it, then board submit it "
              "(board done --no-review only for a task that holds no files). When you finally stop, tell the owner one line only, "
              "for example: 'T1 done'." % picked[0])


def open_tasks(tasks):
    return sorted([t for t in tasks.values() if t["status"] == "incomplete"], key=lambda t: t["incomplete_at"] or 0)


def wrap_claim(orig):
    def run(con, a, me):
        if not getattr(a, "id", None):
            tasks = core.all_tasks(con)
            if not core.active_task(tasks, me) and not core.waiting_reviews(tasks, me) and open_tasks(tasks):
                a.id = open_tasks(tasks)[0]["id"]  # an abandoned task comes before new work
        orig(con, a, me)
        after_claim(con, me)
    return run


def wrap_finish(kind):
    def wrapper(orig):
        def run(con, a, me):
            tid = core.norm_id(a.id)
            t = core.all_tasks(con).get(tid)
            fresh = bool(t) and t["status"] == "claimed" and (t["owner"] == me or getattr(a, "force", False))
            closing = bool(t) and t["status"] == "passed"
            if fresh and (kind == "submit" or getattr(a, "no_review", False)):
                auto_takeover(con, t, me)
                require_takeover(t, me)  # still enforced: fails only if a file could not take the comment
                changed = capture_diffs(con, t, kind)
                if not (getattr(a, "changed", "") or "").strip():
                    a.changed = ",".join(changed)
                if kind == "submit":  # what the author leaves now is what the reviewer must get
                    v3().gitmod.record_submit(con, tid, [x for x in a.changed.split(",") if x.strip()])
            orig(con, a, me)
            if fresh or closing:
                with core.tx(con):
                    clear_takeover(con, tid)
                chain(con, me)
        return run
    return wrapper


def wrap_after(orig):
    def run(con, a, me):
        orig(con, a, me)
        chain(con, me)
    return run


def wrap_next(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        inc = open_tasks(tasks)
        if inc and not core.active_task(tasks, me):
            print("TAKE OVER - an agent went silent and left unfinished work:")
            for t in inc:
                print('  %s "%s" - left by %s; partly written: %s' % (
                    t["id"], t["title"], t["prev_owner"], ", ".join(core.jl(t["partial"])[:5]) or "-"))
            print("Take it:  board claim %s --as %s" % (inc[0]["id"], me))
            print()
        orig(con, a, me)
    return run


# ------------------------------------------------------------ small commands

WORKER_PROMPT = """You are a worker agent called {name} on a shared project. A task board coordinates all agents.
Use the board command for everything below, always with --as {name}. Every tool call costs a model turn, so:
  - put independent steps in ONE turn (several tool calls at once: write file A, write file B, run the check);
  - chain dependent steps in ONE command (write && check && submit);
  - do not read files the brief already shows you; to call other code, its code map is enough (more: board map NAME).

0. If the board says PLANNING, follow it: interview the owner, write the plan (board plan format), board plan submit PATH.
1. Start with: board wait --as {name}. It hands you your work (the brief is printed with it).
2. Work only on the files your task lists. Write them all, then submit in the same turn: board submit TASK --as {name}
   --result "one line" --wait (a whole module: board submit M1 ...). board submit loads and starts your code together
   with main first (and runs the owner-approved checks, if there are any): if that fails it prints where and why and
   nothing is submitted; fix it and submit again. (board try does the same without submitting, if you want it midway.)
   Write the least code that fully meets the spec: no options, layers, helpers or comments nobody asked for. But
   never cut validation, errors or edge cases the spec names. Write no test files unless your task
   lists them: the board runs the product itself, and the reviewer tries it on examples from the spec.
3. --wait hands you the next work or review in the same command. A task that holds no files: board done TASK --no-review.
4. If the board suggests a split (SPLIT?), split only parts you have not started and that do not use each other:
   board split TASK --piece "files=a.py;provides=f" --piece "files=b.py;provides=g". Otherwise ignore it.
5. To review another agent's work (board test, or board test M1): it runs the checks and shows the diff. Do not edit.
   Then: board pass ID --close --wait (with the --example parts the review asks for), or board fail ID --reason "..." --wait (a module: board fail M1 --tasks T3 ...).
   START A REVIEWER: your own work builds on that module, so you never review it. Start the subagent with the prompt
   the board prints, in the background if you can, and go on with your own work at once.
   A mistake in work that is already finished: board bug TASK "file: what is wrong, which spec rule". The board makes a
   task that fixes it; a note (board post) fixes nothing.
6. Do not stop and do not ask the human. Follow every CONTINUE line. Stop only at "NOTHING LEFT FOR YOU. Tell the
   owner", then report one line.
7. If the board hands you a task another agent left unfinished, read its partly written files first and finish them.
   At submit the board adds the takeover comment itself.
8. When the owner has set up git, the board commits and pushes a module itself once it passes: never commit or push
   yourself. Otherwise never commit without the git lock and a passed module. Never use --no-verify or force-push.
"""


def cmd_prompt(con, a, me):
    print(WORKER_PROMPT.replace("{name}", me or "NAME"))


def cmd_heartbeat(con, a, me):
    print("alive: %s. Board commands and file changes both count as activity; a task is reopened after %g quiet minutes."
          % (me, INACTIVE_MINUTES))


def cmd_sweep(con, a, me):
    opened = sweep(con, me)
    if opened:
        print("Reopened: %s" % ", ".join(opened))
    else:
        print("Nothing inactive (limit: %g min)." % INACTIVE_MINUTES)


def cmd_diff(con, a, me):
    tid = core.norm_id(a.id)
    rows = con.execute("SELECT path, kind, added, removed, diff FROM diffs WHERE task=? AND path != '' ORDER BY path",
                       (tid,)).fetchall()
    if not rows:
        print("No diff stored for %s yet (the board captures it when the task is submitted)." % tid)
        return
    if a.path:
        for r in rows:
            if r["path"] == core.norm_path(a.path):
                print(r["diff"])
                return
        raise core.Refuse("no stored diff for that file in %s" % tid)
    for r in rows:
        print("%-10s +%-5d -%-5d %s" % (r["kind"], r["added"], r["removed"], r["path"]))


def cmd_audit(con, a, me):
    tasks = core.all_tasks(con)
    held = []
    for t in tasks.values():
        if t["status"] in core.HELD:
            held += core.jl(t["files"]) + core.jl(t["changed"])
    names = undeclared_since(time.time() - a.minutes * 60, set(tracked_files(held)), limit=200)
    if not names:
        print("No file changed in the last %d min outside the running tasks." % a.minutes)
        return
    print("%d file(s) changed in the last %d min that no running task covers (an owner edit is fine; an agent edit is not):"
          % (len(names), a.minutes))
    for n in names[:40]:
        print("  %s" % n)
    if len(names) > 40:
        print("  ... and %d more" % (len(names) - 40))


def cmd_guard_commit(con, a, me):
    """Called by .githooks/pre-commit. A refusal (exit code 1) blocks the commit. Only active inside the Docker
    sandbox (or with BOARD_ENFORCE=1): the owner's commits from his own PC are never blocked."""
    flag = os.environ.get("BOARD_ENFORCE")
    if flag == "0" or (flag != "1" and not os.path.exists("/.dockerenv")):
        return
    try:
        # The shared repo's own config is agent-writable: never let it name a program to run (fsmonitor, hooks),
        # and ignore the user/system config; trust for this one folder is passed on the command line instead.
        genv = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        out = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
                              "-c", "safe.directory=" + core.ROOT, "-C", core.ROOT, "diff", "--cached", "--name-only"],
                             capture_output=True, text=True, timeout=30, env=genv).stdout
    except (OSError, subprocess.SubprocessError):
        raise core.Refuse("commit blocked: could not ask git which files are staged")
    staged = [s.strip() for s in out.splitlines() if s.strip()]
    if not staged:
        return
    lock = [l for l in core.live_locks(con) if l["name"] == "git"]
    if not lock:
        raise core.Refuse("commit blocked by the task board. Take the git lock first (board lock git --as YOU) and commit "
                          "only a module that passed its test (board test, board pass). The owner: board lock git --as owner.")
    holder = lock[0]["holder"]
    if holder == "owner":
        return
    mine = [t for t in core.all_tasks(con).values() if t["status"] == "passed" and t["reviewer"] == holder]
    if not mine:
        raise core.Refuse("commit blocked: %s holds the git lock but has no module that passed its test "
                          "(board test, then board pass)." % holder)
    allowed = []
    for t in mine:
        allowed += [core.norm_path(p) for p in (core.jl(t["changed"]) or core.jl(t["files"]))]
    allowed += [core.norm_path(x) for x in config().get("always_allow", [])]
    bad = [f for f in staged if not any(core.overlap(f, p) for p in allowed if p)]
    if bad:
        raise core.Refuse("commit blocked: these staged files are not part of your passed module: %s. Unstage them "
                          "(git restore --staged FILE) and commit only: %s"
                          % (", ".join(bad[:10]), ", ".join(allowed[:10])))
    print("board: commit allowed for %s (%s)" % (holder, ", ".join(t["id"] for t in mine)))


def cmd_serve(con, a, me):
    import board_web
    board_web.core = core
    board_web.extra = sys.modules[__name__]
    if a.view:
        board_web.publish(a.view)
    board_web.serve(a.host, a.port)


def export_dashboard(con):
    for fn in core.HOOKS["before_export"]:
        fn(con)
    import board_web
    board_web.core = core
    board_web.extra = sys.modules[__name__]
    board_web.write_static(con)
    for fn in core.HOOKS["after_export"]:
        fn(con)


# ------------------------------------------------------------------ usage log
# Counts what each board command printed (what the agent has to read) and typed. Real character counts, not token
# estimates: the model's own token use is only visible in the provider's usage meters.

class _Count:
    """Stream wrapper that counts the characters written through it."""

    def __init__(self, stream, box):
        self.stream, self.box = stream, box

    def write(self, s):
        self.box[0] += len(s)
        return self.stream.write(s)

    def flush(self):
        return self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


_USAGE = {"t0": 0.0, "out": [0], "in": 0, "on": False}


def usage_start():
    _usage_start_inner()
    v3().install_filter()


def _usage_start_inner():
    if os.environ.get("BOARD_USAGE") == "0":
        return
    _USAGE["t0"] = time.time()
    _USAGE["out"][0] = 0
    _USAGE["in"] = len(" ".join(sys.argv[1:]))
    _USAGE["on"] = True
    sys.stdout = _Count(sys.stdout, _USAGE["out"])
    sys.stderr = _Count(sys.stderr, _USAGE["out"])


def usage_end(con, a, me, code):
    """One row per command. The log must never break a command, so every failure here is swallowed."""
    if not _USAGE["on"] or a.cmd in ("serve", "watch", "usage"):
        return
    try:
        tid = ""
        raw = getattr(a, "id", None)
        if isinstance(raw, str) and re.match(r"^[Tt]\d+$", raw.strip()):
            tid = raw.strip().upper()
        elif me:
            mine = core.active_task(core.all_tasks(con), me)
            tid = mine["id"] if mine else ""
        with core.tx(con):
            con.execute("INSERT INTO usage(ts,agent,task,cmd,in_chars,out_chars,ms,refused) VALUES(?,?,?,?,?,?,?,?)",
                        (time.time(), me or "", tid, a.cmd, _USAGE["in"], _USAGE["out"][0],
                         int((time.time() - _USAGE["t0"]) * 1000), 1 if code else 0))
    except Exception:
        pass


def cmd_usage(con, a, me):
    where, args = ["agent != ''"], []
    if not a.all:
        where.append("agent != 'owner'")
    if a.by:
        where.append("agent = ?")
        args.append(core.norm_id(a.by))
    if a.task:
        where.append("task = ?")
        args.append(core.norm_id(a.task))
    if a.since:
        where.append("ts >= ?")
        args.append(time.time() - a.since * 60)
    w = " AND ".join(where)

    def grp(col, order):
        return con.execute("SELECT %s k, COUNT(*) n, SUM(out_chars) o, SUM(in_chars) i, SUM(ms) t, SUM(refused) r "
                           "FROM usage WHERE %s GROUP BY %s ORDER BY %s" % (col, w, col, order), args).fetchall()

    tot = con.execute("SELECT COUNT(*) n, COALESCE(SUM(out_chars),0) o, COALESCE(SUM(in_chars),0) i, "
                      "COALESCE(SUM(ms),0) t, COALESCE(SUM(refused),0) r FROM usage WHERE %s" % w, args).fetchone()
    if a.json:
        print(json.dumps({"total": dict(tot), "by_command": [dict(r) for r in grp("cmd", "o DESC")],
                          "by_task": [dict(r) for r in grp("task", "k")], "by_agent": [dict(r) for r in grp("agent", "k")]}))
        return
    if not tot["n"]:
        print("No usage logged yet.")
        return
    print("USAGE (characters printed to agents / typed by them; real counts, not token estimates)")
    for title, col, order in (("by command", "cmd", "o DESC"), ("by task", "task", "k"), ("by agent", "agent", "k")):
        print(title)
        for r in grp(col, order):
            print("  %-12s calls %-4d out %-7d in %-6d refused %d" % (r["k"] or "(none)", r["n"], r["o"] or 0, r["i"] or 0, r["r"] or 0))
    print("total  calls %d  out %d  in %d  refused %d  board time %.1fs" % (tot["n"], tot["o"], tot["i"], tot["r"], tot["t"] / 1000.0))


# ------------------------------------------------------------ hooks into board.py

def patch_core():
    """Teach the core about the INCOMPLETE state through its hooks."""
    core.RANK.setdefault("INCOMPLETE", -1)
    core.add_held("incomplete")

    def state_of(t, tasks):
        return "INCOMPLETE" if t["status"] == "incomplete" else None

    def who_label(t, seen):
        if t["status"] == "incomplete":
            return "left by %s %s - open for takeover" % (t["prev_owner"] or "?", core.ago(t["incomplete_at"]))
        return None

    def event_core(ev, tasks):
        return event_text(ev, tasks, json.loads(ev["detail"] or "{}"))

    def ping_text(s, ev, tasks, me):
        return s if me == "owner" else core.indented(s + ping_hint(ev, tasks, me, core.active_task(tasks, me)))

    core.add_hook("state", state_of)
    core.add_hook("who", who_label)
    core.add_hook("event_text", event_core)
    core.add_hook("ping_line", ping_text)


def register(sub, cmd):
    core.AGENT_CMDS.update({"heartbeat", "takeover-note"})
    patch_core()
    cmd("heartbeat", cmd_heartbeat, "tell the board you are alive during a long build or test")
    cmd("takeover-note", cmd_takeover_note, "add the end-of-file comment for work another agent left").add_argument("id")
    cmd("sweep", cmd_sweep, "reopen tasks whose agent has been inactive")
    cmd("audit", cmd_audit, "files changed recently that no running task covers").add_argument("--minutes", type=int, default=120)
    cmd("guard-commit", cmd_guard_commit, "used by the git pre-commit hook")
    sp = cmd("diff", cmd_diff, "show the diff the board stored for a task")
    sp.add_argument("id")
    sp.add_argument("path", nargs="?", default="")
    sp = cmd("serve", cmd_serve, "run the dashboard on localhost")
    sp.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 inside Docker")
    sp.add_argument("--port", type=int, default=4747)
    sp.add_argument("--view", default="", help="no port: write the data to this folder for the dashboard's container")
    cmd("prompt", cmd_prompt, "print the instructions to give a worker or sub-agent")
    sp = cmd("usage", cmd_usage, "characters the board printed and agents typed, per command, task and agent")
    sp.add_argument("--by", default="", help="only this agent")
    sp.add_argument("--task", default="", help="only this task")
    sp.add_argument("--since", type=float, default=0, help="only the last N minutes")
    sp.add_argument("--all", action="store_true", help="include the owner's commands")
    sp.add_argument("--json", action="store_true")
    for name, wrap in (("claim", wrap_claim), ("submit", wrap_finish("submit")), ("done", wrap_finish("done")),
                       ("fail", wrap_after), ("next", wrap_next)):
        sp = sub.choices.get(name)
        if sp is not None:
            sp.set_defaults(fn=wrap(sp.get_default("fn")))
    v3().register(sub, cmd)
