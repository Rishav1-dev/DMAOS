"""board_project - the planning phase.  MIT License (see LICENSE).

A fresh board starts in the planning phase. The first agent interviews the owner and submits ONE plan file in the
owner's outline format; the board checks it, the owner approves or rejects it, and on approval the board creates
every module and task at once.

Naming (owner's decision, 2026-11-26):
  modules  A ... Z, then AA, BA, CA ... ZA, then AB, BB ... ZB, and so on: the FIRST letter changes fastest.
           Module n (1-based) is n-1 written in base 26, least significant letter first, with A after Z carrying.
  tasks    "T" + module letters + a number from 1: TA1, TA2 ... TB1 ... TAA1. Old IDs (T1, T2 ...) still work.
"""
import json
import os
import re
import string
import time

core = None  # the running board module (board.py)
v3 = None    # board_v3

LETTERS = string.ascii_uppercase
TASK_RE = re.compile(r"^T([A-Z]+)([1-9][0-9]*)$")


def module_letters(n):
    """1 -> A, 26 -> Z, 27 -> AA, 28 -> BA, 52 -> ZA, 53 -> AB."""
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out += LETTERS[r]
    return out


def module_number(letters):
    """The inverse of module_letters; 0 when the text is not a module name."""
    if not letters or not all(c in LETTERS for c in letters):
        return 0
    n = 0
    for c in reversed(letters):
        n = n * 26 + LETTERS.index(c) + 1
    return n


def task_parts(tid):
    """TAA12 -> ("AA", 12); None for anything else (old T5 style included)."""
    m = TASK_RE.match(tid or "")
    return (m.group(1), int(m.group(2))) if m else None


# ------------------------------------------------------------------ the plan file

MAX_FILE = 2 * 1024 * 1024
MAX_TEXT = 300
SIZES = ("S", "M", "L")
PROJECT_RE = re.compile(r"^project\s*:\s*(.*)$", re.I)
MODULE_RE = re.compile(r"^module\s+([A-Za-z]+)\s*(?::(.*))?$", re.I)
TASK_LINE_RE = re.compile(r"^--(?!-)\s*([A-Za-z0-9]+)\s*:(.*)$")
CHANGE_RE = re.compile(r"^--(?!-)\s*([A-Za-z0-9]+)\s+(edit|drop)\s*:(.*)$", re.I)  # amend an unstarted task
WIDEN_RE = re.compile(r"^module\s+([A-Za-z]+)\s+widen\s*:(.*)$", re.I)  # more folders for an existing module
CHECK_RE = re.compile(r"^----\s*check(\s+manual)?\s*:(.*)$", re.I)
FIELD_RE = re.compile(r"^\s*([A-Za-z]+)\s*:(.*)$")
FIELDS = {"project": ("estimate",), "module": ("folders", "about"), "task": ("files", "needs", "size", "about")}


def read_plan_file(path, root):
    """The text of a plan file. It must be a regular text file inside the project after resolving links, so the
    board (which in hardened mode can read things agents cannot) never reads, or echoes, anything else."""
    rootr = os.path.realpath(root)
    real = os.path.realpath(path if os.path.isabs(path) else os.path.join(rootr, path))
    if not real.startswith(rootr + os.sep):
        raise core.Refuse("the plan file must be inside the project folder")
    if not os.path.isfile(real):
        raise core.Refuse("the plan file is not a regular file")
    if os.path.getsize(real) > MAX_FILE:
        raise core.Refuse("the plan file is larger than 2 MB")
    with open(real, "rb") as f:
        data = f.read(MAX_FILE + 1)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise core.Refuse("the plan file is not text")
    if "\x00" in text:
        raise core.Refuse("the plan file is not text")
    return text


def _fields(rest, kind, ln, errs):
    """'Title | key: value | ...' -> (title, {key: value}); errors appended."""
    parts = rest.split("|")
    title, out = parts[0].strip(), {}
    m = FIELD_RE.match(title)
    if m and m.group(1).lower() in FIELDS[kind]:  # '--TC1 edit: needs: ...' gave the title "needs: ..." (bench run 4)
        title, parts = "", [""] + parts
    for part in parts[1:]:
        m = FIELD_RE.match(part)
        if not m:
            errs.append("line %d: cannot read this line" % ln)
            continue
        key = m.group(1).lower()
        if key not in FIELDS[kind]:
            errs.append("line %d: unknown field '%s'" % (ln, m.group(1)))
            continue
        out[key] = m.group(2).strip()
    return title, out


def _list(text, upper=False):
    items = [x.strip().replace("\\", "/") for x in (text or "").split(",")]
    return [x.upper() if upper else x for x in items if x]


def _bad_folder(f):
    return f.startswith("/") or re.match(r"^[A-Za-z]:", f) or ".." in f.split("/")


def parse(text, first_module=1, task_base=None):
    """Plan text -> (plan dict, errors). Every problem is reported with its line number.
    first_module: the number of the first NEW module (1 for a new project; the next letters for an addition).
    task_base: {letters: highest task number on the board} for existing modules named by a bare 'module X' line."""
    task_base = task_base or {}
    plan = {"project": "", "estimate": "", "modules": [], "edits": [], "drops": [], "widen": []}
    errs = []
    seen_project = False
    mod = task = None
    next_mod = first_module
    next_task = 1
    for ln, raw in enumerate(text.split("\n"), 1):
        line = raw.replace("\r", "").replace("\t", " ").strip()
        if not line or line.startswith("#"):
            continue
        if not seen_project and not PROJECT_RE.match(line):
            errs.append("line %d: the project: line must come first, once" % ln)
            seen_project = True  # report it once, then read the rest
        m = CHECK_RE.match(line)
        if m:
            body = m.group(2).strip()
            if task is None:
                errs.append("line %d: a check must come after a task line" % ln)
            elif not body:
                errs.append("line %d: cannot read this line" % ln)
            else:
                task["checks"].append({"cmd": "" if m.group(1) else body, "text": body})
            continue
        m = CHANGE_RE.match(line)
        if m:  # --TA3 edit: [new title] | needs: ... | files: ... | size: ... | about: ...   or   --TA4 drop: reason
            tid, verb, rest = m.group(1).upper(), m.group(2).lower(), m.group(3).strip()
            task = None
            if verb == "drop":
                if not rest:
                    errs.append("line %d: missing reason" % ln)
                plan["drops"].append({"id": tid, "reason": rest[:MAX_TEXT], "line": ln})
                continue
            title, f = _fields(rest, "task", ln, errs)
            if not title and not f:
                errs.append("line %d: an edit line changes nothing" % ln)
            size = (f.get("size") or "").upper()
            if size and size not in SIZES:
                errs.append("line %d: size must be S, M or L" % ln)
            if len(title) > MAX_TEXT or len(f.get("about", "")) > MAX_TEXT:
                errs.append("line %d: text longer than %d characters" % (ln, MAX_TEXT))
            ch = {"id": tid, "line": ln, "title": title}
            if "files" in f:
                ch["files"] = _list(f["files"])
            if "needs" in f:
                ch["needs"] = _list(f["needs"], True)
            if size:
                ch["size"] = size
            if "about" in f:
                ch["about"] = f["about"]
            plan["edits"].append(ch)
            continue
        m = WIDEN_RE.match(line)
        if m:  # module B widen: src/orders/, more/
            folders = _list(m.group(2))
            if not folders:
                errs.append("line %d: missing folders" % ln)
            for d in folders:
                if _bad_folder(d):
                    errs.append("line %d: folder %s must be relative, without .." % (ln, d))
            plan["widen"].append({"letters": m.group(1).upper(), "folders": folders, "line": ln})
            task = None
            continue
        m = TASK_LINE_RE.match(line)
        if m:
            tid = m.group(1).upper()
            title, f = _fields(m.group(2), "task", ln, errs)
            parts = task_parts(tid)
            if mod is None:
                errs.append("line %d: a task must come after a module line" % ln)
                continue
            if not parts:
                errs.append("line %d: cannot read this line" % ln)
                continue
            if parts[0] != mod["letters"]:
                errs.append("line %d: %s belongs to module %s, not %s" % (ln, tid, parts[0], mod["letters"]))
            elif parts[1] != next_task:
                errs.append("line %d: %s comes before T%s%d" % (ln, tid, mod["letters"], next_task))
            next_task = parts[1] + 1
            for need, val in (("title", title), ("files", f.get("files")), ("size", f.get("size"))):
                if not val:
                    errs.append("line %d: missing %s" % (ln, need))
            size = (f.get("size") or "").upper()
            if size and size not in SIZES:
                errs.append("line %d: size must be S, M or L" % ln)
            if len(title) > MAX_TEXT or len(f.get("about", "")) > MAX_TEXT:
                errs.append("line %d: text longer than %d characters" % (ln, MAX_TEXT))
            task = {"id": tid, "title": title, "files": _list(f.get("files")), "needs": _list(f.get("needs"), True),
                    "size": size, "about": f.get("about", ""), "line": ln, "checks": []}
            mod["tasks"].append(task)
            continue
        m = MODULE_RE.match(line)
        if m:
            letters, rest = m.group(1).upper(), m.group(2)
            task = None
            if rest is None:  # a bare 'module X': more tasks for an existing module
                mod = {"letters": letters, "title": "", "folders": [], "about": "", "line": ln, "existing": True,
                       "tasks": []}
                next_task = task_base.get(letters, 0) + 1
            else:
                title, f = _fields(rest, "module", ln, errs)
                n = module_number(letters)
                if n != next_mod:
                    errs.append("line %d: module %s comes before module %s" % (ln, letters, module_letters(next_mod)))
                next_mod = n + 1
                if not title:
                    errs.append("line %d: missing title" % ln)
                if not f.get("folders"):
                    errs.append("line %d: missing folders" % ln)
                if len(title) > MAX_TEXT or len(f.get("about", "")) > MAX_TEXT:
                    errs.append("line %d: text longer than %d characters" % (ln, MAX_TEXT))
                folders = _list(f.get("folders"))
                for d in folders:
                    if _bad_folder(d):
                        errs.append("line %d: folder %s must be relative, without .." % (ln, d))
                mod = {"letters": letters, "title": title, "folders": folders, "about": f.get("about", ""), "line": ln,
                       "existing": False, "tasks": []}
                next_task = 1
            plan["modules"].append(mod)
            continue
        m = PROJECT_RE.match(line)
        if m:
            if plan["project"] or plan["modules"]:
                errs.append("line %d: the project: line must come first, once" % ln)
                continue
            seen_project = True
            title, f = _fields(m.group(1), "project", ln, errs)
            plan["project"], plan["estimate"] = title or "(no name)", f.get("estimate", "")
            continue
        errs.append("line %d: cannot read this line" % ln)
    if not seen_project:
        errs.append("line 1: the project: line must come first, once")
    return plan, errs


# ------------------------------------------------------------------ checking a plan against itself and the board

LIMITS = {"modules": ("plan_max_modules", 60), "module_tasks": ("plan_max_module_tasks", 50),
          "tasks": ("plan_max_tasks", 2000)}


def limits(con):
    out = {}
    for name, (key, default) in LIMITS.items():
        try:
            out[name] = int(v3.setting(con, key, str(default)))
        except ValueError:
            out[name] = default
    return out


def _inside(path, folder):
    return path == folder or path.startswith(folder + "/")


def board_modules(con):
    """{name: [folders]} of the modules on the board."""
    return {r["name"]: [core.norm_path(p) for p in core.jl(r["paths"])] for r in con.execute("SELECT name, paths FROM modules")}


def board_bases(con, tasks=None):
    """(highest module number on the board, {letters: highest task number}). Task IDs from the board's history
    count too, so a removed task's ID is never handed out again (its old checks and events would attach to it)."""
    tasks = tasks if tasks is not None else core.all_tasks(con)
    top = max([module_number(m) for m in board_modules(con)] + [0])
    base = {}
    seen = set(tasks) | {r["task"] for r in con.execute("SELECT DISTINCT task FROM events WHERE task LIKE 'T%'")}
    for tid in seen:
        parts = task_parts(tid)
        if parts:
            base[parts[0]] = max(base.get(parts[0], 0), parts[1])
            top = max(top, module_number(parts[0]))
    return top, base


def _loop(graph):
    """The first dependency loop as a list of IDs (first ID repeated at the end), or None."""
    state = {}
    for start in graph:
        if state.get(start):
            continue
        stack, path = [(start, iter(graph.get(start, ())))], [start]
        state[start] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
                path.pop()
            elif state.get(nxt) == 1:
                return path[path.index(nxt):] + [nxt]
            elif not state.get(nxt):
                state[nxt] = 1
                stack.append((nxt, iter(graph.get(nxt, ()))))
                path.append(nxt)
    return None


def validate(con, plan, addition):
    errs = []
    tasks = core.all_tasks(con)
    onboard = board_modules(con)
    changes = plan.get("edits", []) + plan.get("drops", []) + plan.get("widen", [])
    if not addition and changes:
        errs.append("line %d: edit, drop and widen lines only change a running board" % changes[0]["line"])
    if not addition and (tasks or onboard):
        return errs + ["the board already has work: submit this as an addition in the work phase"]
    folders = {m: list(f) for m, f in onboard.items()}  # module -> normalised folders, board first
    for mod in plan["modules"]:
        L = mod["letters"]
        if mod["existing"]:
            if L not in onboard:
                errs.append("line %d: module %s does not exist yet" % (mod["line"], L))
            continue
        if L in onboard:
            errs.append("line %d: module %s already exists (use a bare 'module %s' line to add tasks)" % (mod["line"], L, L))
            continue
        mine = []
        for raw in mod["folders"]:
            d = core.norm_path(raw)
            for other, theirs in folders.items():
                hit = next((o for o in theirs if _inside(d, o) or _inside(o, d)), None)
                if hit is not None:
                    shown = next((x for m in plan["modules"] if m["letters"] == other for x in m["folders"]
                                  if core.norm_path(x) == hit), hit)
                    errs.append("line %d: folder %s overlaps module %s's folder %s" % (mod["line"], raw, other, shown))
                    break
            mine.append(d)
        folders[L] = mine
    for w in plan.get("widen", []):
        L = w["letters"]
        if L not in onboard:
            errs.append("line %d: module %s does not exist yet" % (w["line"], L))
            continue
        for raw in w["folders"]:
            d = core.norm_path(raw)
            for other, theirs in folders.items():
                hit = next((o for o in theirs if other != L and (_inside(d, o) or _inside(o, d))), None)
                if hit is not None:
                    errs.append("line %d: folder %s overlaps module %s's folder %s" % (w["line"], raw, other, hit))
                    break
            folders[L] = folders.get(L, []) + [d]
    known = set(tasks) | {t["id"] for m in plan["modules"] for t in m["tasks"]}
    graph = {tid: core.jl(t["needs"]) for tid, t in tasks.items()}
    touched = {}
    for ch in plan.get("edits", []) + plan.get("drops", []):
        t = tasks.get(ch["id"])
        if t is None:
            errs.append("line %d: %s does not exist" % (ch["line"], ch["id"]))
        elif t["status"] not in ("todo", "proposed"):
            errs.append("line %d: %s is %s; only tasks nobody has started can be edited or dropped"
                        % (ch["line"], ch["id"], t["status"]))
        elif ch["id"] in touched:
            errs.append("line %d: %s is already changed on line %d" % (ch["line"], ch["id"], touched[ch["id"]]))
        touched.setdefault(ch["id"], ch["line"])
    for ch in plan.get("edits", []):
        t = tasks.get(ch["id"])
        if t is None:
            continue
        own = folders.get(t["module"], [])
        for f in ch.get("files", []):
            if own and not any(_inside(core.norm_path(f), d) for d in own):
                errs.append("line %d: %s is outside module %s's folders" % (ch["line"], f, t["module"]))
        if "needs" in ch:
            for n in ch["needs"]:
                if n not in known or n == ch["id"]:
                    errs.append("line %d: %s needs %s, which does not exist" % (ch["line"], ch["id"], n))
            graph[ch["id"]] = [n for n in ch["needs"] if n in known]
    for mod in plan["modules"]:
        own = folders.get(mod["letters"], [])
        for t in mod["tasks"]:
            for f in t["files"]:
                if own and not any(_inside(core.norm_path(f), d) for d in own):
                    errs.append("line %d: %s is outside module %s's folders" % (t["line"], f, mod["letters"]))
            for n in t["needs"]:
                if n not in known:
                    errs.append("line %d: %s needs %s, which does not exist" % (t["line"], t["id"], n))
            graph[t["id"]] = [n for n in t["needs"] if n in known]
    dropped = {d["id"]: d["line"] for d in plan.get("drops", []) if d["id"] in tasks}
    for d in dropped:
        graph.pop(d, None)
    for tid in sorted(graph):
        for n in graph[tid]:
            if n in dropped:
                errs.append("line %d: %s still needs %s (edit its needs in this plan)" % (dropped[n], tid, n))
    loop = _loop(graph)
    if loop:
        errs.append("dependency loop: " + " -> ".join(loop))
    lim = limits(con)
    new_modules = [m for m in plan["modules"] if not m["existing"]]
    if len(onboard) + len(new_modules) > lim["modules"]:
        errs.append("too many modules: %d (limit %d)" % (len(onboard) + len(new_modules), lim["modules"]))
    for mod in plan["modules"]:
        have = sum(1 for t in tasks.values() if t["module"] == mod["letters"]) if mod["existing"] else 0
        if have + len(mod["tasks"]) > lim["module_tasks"]:
            errs.append("module %s has too many tasks: %d (limit %d)" % (mod["letters"], have + len(mod["tasks"]),
                                                                        lim["module_tasks"]))
    count = sum(len(m["tasks"]) for m in plan["modules"])
    if count > lim["tasks"]:
        errs.append("too many tasks: %d (limit %d)" % (count, lim["tasks"]))
    return errs


def check_text(con, text, addition):
    """Parse and validate a plan against the board as it stands. -> (plan, errors)."""
    tasks = core.all_tasks(con)
    top, base = board_bases(con, tasks)
    plan, errs = parse(text, first_module=(top + 1) if addition else 1, task_base=base)
    return plan, errs + validate(con, plan, addition)


# ------------------------------------------------------------------ phase, planner and the planning gate

ALLOWED = {"status", "whoami", "wait", "plan", "prompt", "post", "inbox", "usage"}
MACHINE_CALLS = {"prompt", "review-status"}  # the MCP server runs these itself; their output never reaches the agent
PLANNING_TEXT = ("PLANNING: you are the planner. Ask the owner what the project is, how big, its parts. Then write the "
                 "plan file (format: board plan format) and run board plan submit PATH.")


def migrate(con):
    con.executescript("""
CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY AUTOINCREMENT, ver INTEGER, kind TEXT, by_agent TEXT,
    path TEXT, text TEXT, status TEXT, reason TEXT, created REAL, decided REAL);
CREATE TABLE IF NOT EXISTS plan_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, status TEXT,
    assigned TEXT, created REAL, done REAL, plan_ver INTEGER);
""")
    if "request" not in {r[1] for r in con.execute("PRAGMA table_info(plans)")}:
        con.execute("ALTER TABLE plans ADD COLUMN request INTEGER")


# ------------------------------------------------------------------ owner requests: features asked for mid-project

MAX_REQUEST = 2000


def request_for(con, me):
    """The oldest open owner request this agent should plan now, or None. It goes to the planner while the planner is
    active, else to whoever uses the board first; nobody is asked while an amendment for it waits for the owner."""
    if not me or me == "owner":
        return None
    row = con.execute("SELECT * FROM plan_requests WHERE status='open' ORDER BY id LIMIT 1").fetchone()
    if row is None or con.execute("SELECT 1 FROM plans WHERE status='pending' AND request=?", (row["id"],)).fetchone():
        return None
    who = row["assigned"] or planner(con)
    if who and who != me and v3.alive(con, who):
        return None
    if row["assigned"] != me:
        with core.tx(con):
            con.execute("UPDATE plan_requests SET assigned=? WHERE id=? AND status='open'", (me, row["id"]))
    return row


def request_banner(row):
    return ("OWNER REQUEST R%d: %s\n  Plan it as an addition to the running board: new tasks, and edit, drop or widen "
            "lines for work nobody has started (board plan format). Then board plan submit PATH; the owner approves it."
            % (row["id"], row["text"]))


def file_request(con, a, me):
    v3.require_owner(me, "board plan request")
    if phase(con) != "work":
        raise core.Refuse("the board is still planning: tell the planner directly")
    text = " ".join((a.path or "").split())
    if not text:
        raise core.Refuse('usage: board plan request "what you want" --as owner')
    if len(text) > MAX_REQUEST:
        raise core.Refuse("the request is longer than %d characters" % MAX_REQUEST)
    with core.tx(con):
        rid = con.execute("INSERT INTO plan_requests(text, status, assigned, created) VALUES(?,?,?,?)",
                          (text, "open", "", time.time())).lastrowid
        core.add_event(con, "owner", "plan_request", "", req=rid, text=text[:120])
    print("REQUEST R%d recorded. The planner (or the next agent to use the board) plans it; you approve the plan "
          "with board plan show." % rid)


# ------------------------------------------------------------------ the owner's spec (2026-12-08)

MAX_SPEC = 128 * 1024


def cmd_spec(con, a, me):
    """board plan spec: anyone reads the spec; only the owner sets it (inline text, or --file inside the project)."""
    path = getattr(a, "file", "") or ""
    if not path and not a.path:
        text = v3.setting(con, "spec", "")
        print(text if text else "No spec yet. The owner sets it: board plan spec \"TEXT\" --owner (or --file PATH)")
        return
    v3.require_owner(me, "setting the spec (board plan spec)")
    text = read_plan_file(path, core.ROOT) if path else a.path
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise core.Refuse("the spec is empty")
    if len(text) > MAX_SPEC:
        raise core.Refuse("the spec is longer than %d characters" % MAX_SPEC)
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('spec', ?)", (text,))
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('spec_set', ?)", (str(time.time()),))
        core.add_event(con, "owner", "spec_set", "", chars=len(text))
    print("SPEC saved (%d characters). The planner plans from it; agents read it with: board plan spec" % len(text))


def spec_line(con):
    text = v3.setting(con, "spec", "")
    return ("  spec: %d characters, set by the owner (board plan spec)" % len(text)) if text else \
        "  spec: none (the planner planned from what you told it)"


def owner_pending(con):
    """Work that is coming although no task is open: an owner request not planned yet, or a plan waiting for the
    owner. '' when there is none. (Bench run 1: all agents were told to stop while an addition waited.)"""
    row = con.execute("SELECT ver FROM plans WHERE status='pending' ORDER BY id DESC LIMIT 1").fetchone()
    if row:
        return "plan v%d waits for the owner" % row["ver"]
    row = con.execute("SELECT id FROM plan_requests WHERE status='open' ORDER BY id LIMIT 1").fetchone()
    if row:
        return "the owner's request R%d is being planned" % row["id"]
    return ""


def list_requests(con):
    rows = con.execute("SELECT * FROM plan_requests ORDER BY id").fetchall()
    if not rows:
        print("No requests.")
    for r in rows:
        where = ("plan v%d" % r["plan_ver"]) if r["status"] == "done" else (r["assigned"] or "not picked up yet")
        print("R%d %s (%s) %s" % (r["id"], r["status"], where, r["text"]))


def set_setting(con, key, value):
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, value))


def phase(con):
    """planning | work. A board with no tasks and no modules starts in planning; the owner can set it."""
    p = v3.setting(con, "phase", "")
    if p in ("planning", "work"):
        return p
    has = con.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() or con.execute("SELECT 1 FROM modules LIMIT 1").fetchone()
    return "work" if has else "planning"


def planner(con):
    return v3.setting(con, "planner", "")


def latest(con, by=None):
    """The newest plan version (of one agent, if given)."""
    if by:
        return con.execute("SELECT * FROM plans WHERE by_agent=? ORDER BY id DESC LIMIT 1", (by,)).fetchone()
    return con.execute("SELECT * FROM plans ORDER BY id DESC LIMIT 1").fetchone()


def rejection_news(con, me):
    """The owner's rejection reason, once, for the agent whose plan it was."""
    row = latest(con, me)
    if row and row["status"] == "rejected" and int(v3.setting(con, "plan_seen_" + me, "0") or 0) < row["ver"]:
        set_setting(con, "plan_seen_" + me, str(row["ver"]))
        return "PLAN REJECTED by the owner: %s. Fix the file and run board plan submit PATH again." % row["reason"]
    return None


def planner_banner(con, me):
    news = rejection_news(con, me)
    if news:
        return news
    row = latest(con, me)
    if row and row["status"] == "pending":
        return "PLAN v%d is waiting for the owner. Tell the owner: board plan show --as owner" % row["ver"]
    spec = v3.setting(con, "spec", "")
    if spec:
        text = ("PLANNING: you are the planner. The owner's spec: board plan spec (read all of it). Plan the project "
                "from it: write the plan file (format: board plan format) and run board plan submit PATH.")
        stamp = v3.setting(con, "spec_set", "")
        if v3.setting(con, "spec_seen_" + me, "") != stamp:  # the whole spec once, so the planner needs no command
            set_setting(con, "spec_seen_" + me, stamp)
            text += "\n== THE OWNER'S SPEC ==\n%s\n== END OF SPEC ==" % spec
        return text
    return PLANNING_TEXT


def gate(name, fn):
    """Agents only (the owner and anonymous callers pass): in planning, elect the planner, tell every agent what is
    going on, and refuse everything but the planning commands."""
    def run(con, a, me):
        reading = name == "plan" and getattr(a, "action", "") in ("spec", "format") and not getattr(a, "path", "")
        machine = name in MACHINE_CALLS  # the MCP server's own calls: their output never reaches the agent
        import board_git
        line = board_git.notice(name)  # git not set up: say so on every command, so nobody is left guessing
        if line:
            print(line)
        if me and me != "owner" and not reading and not machine:  # reading the spec or the format elects no one
            if phase(con) == "planning":
                who = planner(con)
                if not who:
                    set_setting(con, "planner", me)
                    who = me
                print(planner_banner(con, me) if me == who else
                      "%s is planning the project with the owner; run board wait" % who)
                if name not in ALLOWED:
                    raise core.Refuse("the board is in planning (%s is planning with the owner): run board wait" % who)
            else:
                news = rejection_news(con, me)  # an addition the owner rejected
                if news:
                    print(news)
                req = request_for(con, me)
                if req:
                    print(request_banner(req))
        fn(con, a, me)
    return run


def wrap_all(sub):
    """Called last in board_v3.register, so the gate is the outermost wrapper of every command."""
    for name, sp in sub.choices.items():
        sp.set_defaults(fn=gate(name, sp.get_default("fn")))


# ------------------------------------------------------------------ board plan: format, submit, show, reject, approve, release

FORMAT = """THE PLAN FILE (one file; the board checks all of it and lists every problem with its line number)

# comments and blank lines are ignored
project: Shop app | estimate: about 30 hours for 2 agents
module A: Auth | folders: src/auth/ | about: login, logout, sessions
--TA1: Login form | files: src/auth/login.py | size: M | about: form posts to /login, errors shown inline
----check: python3 -m pytest tests/test_login.py
----check manual: the error message is readable on mobile
--TA2: Logout | files: src/auth/logout.py | needs: TA1 | size: S
module B: Cart | folders: src/cart/
--TB1: Cart model | files: src/cart/model.py | needs: TA1 | size: L

Rules
- project: first, once. estimate: is your own guess, shown to the owner.
- Modules in order A, B ... Z, then AA, BA, CA ... ZA, then AB, BB ... (the first letter changes fastest).
  module X: Title | folders: a/, b/ [| about: text]. Folders are relative and no two modules share or nest one.
- Tasks under their module, numbered from 1: --TXn: Title | files: a, b | size: S|M|L [| needs: TA1, TB2]
  [| about: text]. Every file lies inside its module's folders. about becomes the task brief.
- ----check: COMMAND (run by the board once the owner approves it) and ----check manual: TEXT, under a task.
- Adding to a running board: the same file shape. A bare "module A" line (no title) adds tasks to the existing
  module A, numbered after its last task; new modules continue the lettering.
- An addition may also change work nobody has started (each on its own line):
  --TA3 edit: [new title] | needs: TA1, TC2 | files: ... | size: M | about: ...   (only the fields given change)
  --TA4 drop: why it is no longer needed   (any task that needs TA4 must be edited in the same plan)
  module B widen: src/orders/              (more folders for an existing module)
- The owner asks for features with board plan request "TEXT"; the planner (or the next agent) gets it and
  submits an addition for it.
- Then: board plan submit PATH (a file inside the project)."""

def decision(ver):
    """The owner's decision lines; every one names the version, so a decision binds to the plan that was read."""
    return ["To approve:                 board plan approve --version %d --as owner" % ver,
            "To approve with its checks: board plan approve --version %d --with-checks --as owner" % ver,
            'To reject:                  board plan reject --version %d --as owner --reason "what is wrong"' % ver]


def need_version(row, a, what):
    """The decision must name the pending version the owner was shown: a newer submit never rides on an old OK."""
    if not row:
        raise core.Refuse("no plan is waiting")
    ver = getattr(a, "version", None)
    if ver is None:
        raise core.Refuse("name the plan version you read: board plan %s --version %d --as owner "
                          "(board plan show lists what v%d contains)" % (what, row["ver"], row["ver"]))
    if ver != row["ver"]:
        raise core.Refuse("the plan waiting now is v%d, not v%d: read it again (board plan show --as owner), then "
                          "board plan %s --version %d --as owner" % (row["ver"], ver, what, row["ver"]))
SIZE_UNITS = {"S": 1, "M": 2, "L": 4}


def pending(con):
    return con.execute("SELECT * FROM plans WHERE status='pending' ORDER BY id DESC LIMIT 1").fetchone()


def _agents(con):
    names = [x for x in v3.setting(con, "agents", "").split(",") if x.strip()]
    if names:
        return len(names)
    try:  # the agents set up for this board (bench run 1: only the planner had joined yet, so "2" was a guess)
        n = con.execute("SELECT COUNT(*) FROM identities WHERE name != 'owner'").fetchone()[0]
    except Exception:
        n = 0
    return n or 2


def _duration(hours):
    """About how long, in words that fit the size: minutes below an hour (a small plan is not "0.0 h")."""
    if hours < 1:
        return "%d min" % max(1, round(hours * 60))
    return ("%.1f h" % hours) if hours < 10 else ("%.0f h" % hours)


def _changes(old, new):
    """What changed between two parsed plans, per module."""
    a = {m["letters"]: m for m in old["modules"]}
    b = {m["letters"]: m for m in new["modules"]}
    out = []
    for L in sorted(set(a) | set(b), key=module_number):
        if L not in a:
            out.append("%s new" % L)
        elif L not in b:
            out.append("%s removed" % L)
        else:
            d = len(b[L]["tasks"]) - len(a[L]["tasks"])
            if d:
                out.append("%s %+d tasks" % (L, d))
            elif [(t["title"], t["files"], t["needs"], t["size"], t["about"], t["checks"]) for t in a[L]["tasks"]] != \
                    [(t["title"], t["files"], t["needs"], t["size"], t["about"], t["checks"]) for t in b[L]["tasks"]]:
                out.append("%s tasks changed" % L)
            if a[L]["folders"] != b[L]["folders"]:
                out.append("%s folders changed" % L)
            if (a[L]["title"], a[L]["about"]) != (b[L]["title"], b[L]["about"]):
                out.append("%s renamed or redescribed" % L)
    return ", ".join(out) or "nothing"


def summary(con, row):
    plan, _ = parse(row["text"], first_module=board_bases(con)[0] + 1 if row["kind"] == "addition" else 1,
                    task_base=board_bases(con)[1])
    tasks = [t for m in plan["modules"] for t in m["tasks"]]
    checks = [c for t in tasks for c in t["checks"]]
    units = sum(SIZE_UNITS.get(t["size"], 2) for t in tasks)
    agents = _agents(con)
    hours = units * plan_module().secs_per_unit(con) / agents / 3600.0
    lines = ['PLAN v%d from %s: "%s", %d modules, %d tasks, %d draft checks%s' % (
        row["ver"], row["by_agent"], plan["project"], len(plan["modules"]), len(tasks), len(checks),
        (" (an addition to the running board%s)" % (", for request R%d" % row["request"] if row["request"] else ""))
        if row["kind"] == "addition" else "")]
    lines.append("  planner's estimate: %s | board's estimate: about %s for %d agents" % (
        plan["estimate"] or "(none)", _duration(hours), agents))
    lines.append(spec_line(con))
    prev = con.execute("SELECT * FROM plans WHERE id < ? AND by_agent=? ORDER BY id DESC LIMIT 1",
                       (row["id"], row["by_agent"])).fetchone()
    if prev is not None and prev["status"] == "rejected":
        old, _ = parse(prev["text"], first_module=board_bases(con)[0] + 1 if prev["kind"] == "addition" else 1,
                       task_base=board_bases(con)[1])
        lines.append("  changed since v%d (rejected): %s" % (prev["ver"], _changes(old, plan)))
    owner_of = {t["id"]: m["letters"] for m in plan["modules"] for t in m["tasks"]}
    for m in plan["modules"]:
        outside = sorted({(owner_of.get(n) or (task_parts(n) or ("?",))[0]) for t in m["tasks"] for n in t["needs"]}
                         - {m["letters"]}, key=module_number)
        label = "%s %s (%s)" % (m["letters"], m["title"], ", ".join(m["folders"])) if not m["existing"] else \
            "%s (existing) +" % m["letters"]
        lines.append("  %s %d tasks, needs %s" % (label, len(m["tasks"]),
                                                  ", ".join(outside) if outside else "nothing outside " + m["letters"]))
    for ch in plan.get("edits", []):
        what = [k for k in ("title", "files", "needs", "size", "about") if (ch.get(k) if k == "title" else k in ch)]
        lines.append("  edits %s: %s" % (ch["id"], ", ".join(what)))
    for d in plan.get("drops", []):
        lines.append("  drops %s: %s" % (d["id"], d["reason"]))
    for w in plan.get("widen", []):
        lines.append("  widens %s: + %s" % (w["letters"], ", ".join(w["folders"])))
    cmds = []
    for c in checks:
        if c["cmd"] and c["cmd"] not in cmds:
            cmds.append(c["cmd"])
    if cmds:  # all of them, in full: approving with checks lets the board run each one
        lines.append("  automatic check commands (%d distinct):" % len(cmds))
        lines += ["    " + c for c in cmds]
    return lines


def plan_module():
    return v3.plan


def cmd_plan(con, a, me):
    act = a.action
    if act == "format":
        print(FORMAT)
    elif act == "submit":
        submit(con, a, me)
    elif act == "spec":
        cmd_spec(con, a, me)
    elif act == "request":
        file_request(con, a, me)
    elif act == "requests":
        list_requests(con)
    elif act == "show":
        v3.require_owner(me, "board plan show")
        row = pending(con)
        if not row:
            print("No plan is waiting.")
            return
        for line in summary(con, row) + decision(row["ver"]):
            print(line)
    elif act == "reject":
        v3.require_owner(me, "board plan reject")
        reason = (a.reason or "").strip()
        if not reason:
            raise core.Refuse('a reason is required: --reason "what is wrong"')
        row = pending(con)
        need_version(row, a, "reject")
        with core.tx(con):
            if con.execute("UPDATE plans SET status='rejected', reason=?, decided=? WHERE id=? AND status='pending'",
                           (reason[:1000], time.time(), row["id"])).rowcount != 1:
                raise core.Refuse("the plan changed while you decided: board plan show --as owner")
            # no event: the planner's banner carries the reason as the first line of its next command
        print("PLAN v%d rejected. The planner sees your reason on its next board command." % row["ver"])
    elif act == "approve":
        v3.require_owner(me, "board plan approve")
        approve(con, a)
    elif act == "release":
        v3.require_owner(me, "board plan release")
        set_setting(con, "planner", "")
        print("Planning released: the next agent to use the board becomes the planner.")


def submit(con, a, me):
    if not me or me == "owner":
        raise core.Refuse("plans come from an agent: board plan submit PATH --as A1")
    addition = phase(con) == "work"
    if not addition and planner(con) and planner(con) != me:
        raise core.Refuse("only the planner (%s) submits the plan" % planner(con))
    if not a.path:
        raise core.Refuse("usage: board plan submit PATH   (format: board plan format)")
    text = read_plan_file(a.path, core.ROOT)
    plan, errs = check_text(con, text, addition)
    if errs:
        print("PLAN NOT ACCEPTED: %d problems" % len(errs))
        for e in errs:
            print(e)
        return
    req = con.execute("SELECT id FROM plan_requests WHERE status='open' AND assigned=? ORDER BY id LIMIT 1",
                      (me,)).fetchone() if addition else None
    with core.tx(con):
        ver = con.execute("SELECT COALESCE(MAX(ver),0) FROM plans").fetchone()[0] + 1
        con.execute("UPDATE plans SET status='superseded', decided=? WHERE status='pending'", (time.time(),))
        con.execute("INSERT INTO plans(ver,kind,by_agent,path,text,status,created,request) VALUES(?,?,?,?,?,?,?,?)",
                    (ver, "addition" if addition else "initial", me, a.path, text, "pending", time.time(),
                     req["id"] if req else None))
        core.add_event(con, me, "plan_submitted", "", ver=ver)
    for line in summary(con, pending(con)):
        print(line)
    print("Tell the owner: board plan show --as owner")


def approve(con, a):
    row = pending(con)
    need_version(row, a, "approve")
    addition = row["kind"] == "addition"
    plan, errs = check_text(con, row["text"], addition)
    if errs:
        raise core.Refuse("the plan no longer fits the board, nothing was created:\n" + "\n".join(errs))
    with_checks = bool(getattr(a, "with_checks", False))
    now = time.time()
    count = nchecks = 0
    with core.tx(con):
        n = con.execute("SELECT COALESCE(MAX(n),0) FROM tasks").fetchone()[0]
        for m in plan["modules"]:
            if not m["existing"]:
                con.execute("INSERT INTO modules(name, paths, created) VALUES(?,?,?)",
                            (m["letters"], json.dumps([core.norm_path(f) for f in m["folders"]]), now))
            for t in m["tasks"]:
                n += 1
                count += 1
                con.execute("INSERT INTO tasks(id,n,title,note,needs,files,status,created_by,created_at,module,brief,ctx,size)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (t["id"], n, t["title"], "", json.dumps(t["needs"]),
                             json.dumps([core.norm_path(f) for f in t["files"]]), "todo", row["by_agent"], now,
                             m["letters"], t["about"], "[]", t["size"]))
                for i, c in enumerate(t["checks"], 1):
                    nchecks += 1
                    con.execute("INSERT INTO checks(task,n,text,cmd,approved,drafted_by,approved_by) VALUES(?,?,?,?,?,?,?)",
                                (t["id"], i, c["text"], c["cmd"], 1 if with_checks else 0, row["by_agent"],
                                 "owner" if with_checks else None))
        also = apply_changes(con, plan)
        if con.execute("UPDATE plans SET status='approved', decided=? WHERE id=? AND status='pending'",
                       (now, row["id"])).rowcount != 1:
            raise core.Refuse("the plan changed while you decided: board plan show --as owner")
        if row["request"]:
            con.execute("UPDATE plan_requests SET status='done', done=?, plan_ver=? WHERE id=?",
                        (now, row["ver"], row["request"]))
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('phase', 'work')")
        core.add_event(con, "owner", "plan_approved", "", ver=row["ver"], tasks=count)
    v3.plan.auto_balance(con)
    print("PLAN v%d APPROVED: %d modules and %d tasks created, %d checks %s. The board is in the work phase." % (
        row["ver"], sum(1 for m in plan["modules"] if not m["existing"]), count, nchecks,
        "approved" if with_checks else "left as drafts"))
    if also:
        print("Also: %s." % ", ".join(also))


def apply_changes(con, plan):
    """Edits, drops and wider folders of an approved addition, inside the approval's transaction. A task that was
    started since the plan was checked stops the whole approval. -> what was done, for the owner."""
    done = []
    for w in plan.get("widen", []):
        row = con.execute("SELECT paths FROM modules WHERE name=?", (w["letters"],)).fetchone()
        paths = core.jl(row["paths"]) + [core.norm_path(f) for f in w["folders"]]
        con.execute("UPDATE modules SET paths=? WHERE name=?", (json.dumps(paths), w["letters"]))
    for ch in plan.get("edits", []):
        sets, vals = [], []
        for key, col in (("files", "files"), ("needs", "needs"), ("size", "size"), ("about", "brief")):
            if key in ch:
                sets.append(col + "=?")
                vals.append(json.dumps([core.norm_path(f) for f in ch["files"]]) if key == "files" else
                            json.dumps(ch["needs"]) if key == "needs" else ch[key])
        if ch["title"]:
            sets.append("title=?")
            vals.append(ch["title"])
        if con.execute("UPDATE tasks SET %s WHERE id=? AND status IN ('todo','proposed')" % ", ".join(sets),
                       vals + [ch["id"]]).rowcount != 1:
            raise core.Refuse("%s was started while you decided; nothing was created" % ch["id"])
        done.append("edited " + ch["id"])
    for d in plan.get("drops", []):
        if con.execute("DELETE FROM tasks WHERE id=? AND status IN ('todo','proposed')", (d["id"],)).rowcount != 1:
            raise core.Refuse("%s was started while you decided; nothing was created" % d["id"])
        core.add_event(con, "owner", "remove", d["id"])
        done.append("dropped " + d["id"])
    done += ["widened " + w["letters"] for w in plan.get("widen", [])]
    return done


def wait_planning(con, a, me):
    """board wait during planning. -> True when the board reached the work phase (the normal wait follows)."""
    limit = getattr(a, "timeout", 0) or v3.WAIT_SECONDS
    t0 = time.time()
    while True:
        if phase(con) == "work":
            return True
        if me == planner(con):
            row = latest(con, me)
            if not row or row["status"] != "pending":
                news = rejection_news(con, me)
                if news:
                    print(news)
                return False
        if time.time() - t0 >= limit:
            print("Still planning after %d s. Run board wait again." % limit)
            return False
        time.sleep(2)
        con.execute("UPDATE agents SET last_seen=? WHERE name=?", (time.time(), me))


def register(sub, cmd):
    core.AGENT_CMDS.update({"plan"})
    sp = cmd("plan", cmd_plan, "planning: format, submit, show, approve, reject, release")
    sp.add_argument("action", choices=["format", "submit", "show", "approve", "reject", "release", "spec", "request",
                                       "requests"])
    sp.add_argument("path", nargs="?", default="")
    sp.add_argument("--reason", default="")
    sp.add_argument("--file", default="", help="owner: board plan spec --file PATH (a file inside the project)")
    sp.add_argument("--with-checks", dest="with_checks", action="store_true")
    sp.add_argument("--version", type=int, default=None, help="owner: the plan version you read (approve, reject)")
    orig = core.event_core

    def event_core(ev, tasks):
        d = json.loads(ev["detail"] or "{}")
        if ev["kind"] == "plan_submitted":
            return "%s submitted plan v%s: the owner reviews it (board plan show --as owner)" % (ev["actor"], d.get("ver"))
        if ev["kind"] == "plan_approved":
            return "the owner approved plan v%s: %s tasks are on the board" % (d.get("ver"), d.get("tasks"))
        if ev["kind"] == "spec_set":
            return "the owner set the spec (%s characters): board plan spec" % d.get("chars")
        if ev["kind"] == "plan_request":
            return "the owner filed request R%s: %s" % (d.get("req"), d.get("text", "board plan requests"))
        return orig(ev, tasks)
    core.event_core = event_core


def next_task_id(con, letters):
    """T + letters + (highest number of that module on the board) + 1."""
    return "T%s%d" % (letters, board_bases(con)[1].get(letters, 0) + 1)


def owner_footer(con):
    """Everything waiting for an owner decision, each with the exact lines to approve or reject it."""
    out = []
    row = pending(con)
    if row:
        out.append("PLAN v%d is waiting: board plan show --as owner" % row["ver"])
    prop = [r["id"] for r in con.execute("SELECT id FROM tasks WHERE status='proposed' ORDER BY n")]
    if prop:
        out += ["Proposed tasks: %s" % ", ".join(prop),
                "  To approve: board approve %s --as owner" % " ".join(prop),
                "  To reject:  board remove %s --as owner" % prop[0]]
    drafts = con.execute("SELECT c.task, c.n FROM checks c JOIN tasks t ON t.id = c.task WHERE c.approved = 0 "
                         "AND t.status != 'done' ORDER BY t.n, c.n").fetchall()
    if drafts:
        tasks = []
        for r in drafts:
            if r["task"] not in tasks:
                tasks.append(r["task"])
        first = [str(r["n"]) for r in drafts if r["task"] == tasks[0]]
        out += ["Draft checks waiting: %d (tasks %s)" % (len(drafts), ", ".join(tasks)),
                "  To approve: board check approve %s %s --as owner" % (tasks[0], " ".join(first)),
                "  To reject:  board check remove %s %s --as owner" % (tasks[0], first[0])]
    flags = con.execute("SELECT COUNT(*) FROM events WHERE kind='auth_flag' AND ts >= ?",
                        (time.time() - 86400,)).fetchone()[0]
    if flags:
        out += ["Failed ID checks flagged: %d" % flags,
                "  To review: board admin failures (root, Exec tab)",
                "  To cut an agent off: sh /opt/dmaos/setup/setup.sh regen NAME --yes"]
    return out
