"""board_plan - effort estimates, balanced work per agent, and independent splits of overrunning tasks.
MIT License (see LICENSE). Everything here is deterministic: the same board state gives the same answer.

  * Effort of a task = what its text, its owner-approved checks and its existing code say about it:
    spec length, number of assertions and heavy (randomised) test loops in the check scripts, and branch counts of
    the files it changes. History calibrates it: the board's own claim-to-submit times give seconds per unit.
  * `board balance`: hands each agent about the same effort (largest first to the least-loaded agent).
  * Automatic balancing deals the work in rounds from a pool: each agent starts with part of it, and whoever
    finishes a round first gets the next one, so a share that turns out bigger than estimated no longer leaves the
    other agent idle. A module is still reviewed once, after its last round.
  * A task that runs much longer than its estimate while another agent is idle gets ONE split suggestion, shown on
    the agent's next `board try` or `board heartbeat`. Splitting is the agent's choice (`board split`), and the board
    accepts only independent pieces: own files each, no piece uses what another provides, moved pieces not started.
    At submit the board reads the real imports and refuses a piece that depends on a sibling.
"""
import argparse
import ast
import json
import math
import os
import re
import time

core = None    # the board module (set by board_v3)
v3 = None      # board_v3

SECS_PER_UNIT = float(os.environ.get("BOARD_SECS_PER_UNIT", "12"))      # before there is history
SPLIT_FACTOR = float(os.environ.get("BOARD_SPLIT_FACTOR", "2"))          # suggest a split at 2x the estimate
SPLIT_MIN = float(os.environ.get("BOARD_SPLIT_MIN_SECONDS", "120"))      # ... and never before this
IDLE_SECONDS = 30                                                        # an agent seen this recently, with no task


def migrate(con):
    have = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    for col in ("split_of", "for_agent"):
        if col not in have:
            try:
                con.execute("ALTER TABLE tasks ADD COLUMN %s TEXT" % col)
            except Exception:
                pass


# ------------------------------------------------------------------------------------------- effort

def _paths_in(cmd, base):
    out = []
    for tok in re.findall(r"[\w./\\-]+\.(?:py|js|sh)\b", cmd or ""):
        for d in (base, core.ROOT):
            p = tok if os.path.isabs(tok) else os.path.normpath(os.path.join(d, tok))
            if os.path.isfile(p):
                out.append(p)
                break
    return out


def _check_files(cmd):
    """The test files a check command runs, following one level of shell wrapper (cd DIR && python3 X)."""
    seen, todo = [], _paths_in(cmd, core.ROOT)
    while todo:
        p = todo.pop()
        if p in seen or len(seen) > 6:
            continue
        seen.append(p)
        if p.endswith(".sh"):
            try:
                text = open(p, encoding="utf-8").read()
            except OSError:
                continue
            m = re.search(r"\bcd\s+(\S+)", text)
            todo += _paths_in(text, m.group(1) if m else os.path.dirname(p))
    return [p for p in seen if not p.endswith(".sh")]


def _check_score(con, tid):
    asserts = heavy = 0
    for r in con.execute("SELECT cmd FROM checks WHERE task=? AND approved=1 AND cmd != ''", (tid,)):
        for f in _check_files(r["cmd"]):
            try:
                text = open(f, encoding="utf-8").read()
            except OSError:
                continue
            asserts += len(re.findall(r"\bassert\b|\ba\.\w+\(|\bok\(|\bno\(|throws\(|raise SystemExit", text))
            heavy += len(re.findall(r"range\(\s*\d{3,}\s*\)|<\s*\d{3,}\s*;", text))
            asserts += len(re.findall(r"^\s*\(\s*[\"']", text, re.M))  # rows of case tables
    return asserts, heavy


def _code_score(t):
    branches = 0
    for p in core.jl(t["files"]):
        full = os.path.join(core.ROOT, p)
        if not os.path.isfile(full):
            continue
        try:
            text = open(full, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            continue
        if p.endswith(".py"):
            try:
                tree = ast.parse(text)
                branches += sum(isinstance(n, (ast.If, ast.For, ast.While, ast.Try, ast.BoolOp, ast.comprehension,
                                               ast.IfExp, ast.With)) for n in ast.walk(tree))
            except (SyntaxError, RecursionError, MemoryError, ValueError):  # agent-written file: never crash scoring
                branches += text.count("\n") // 10
        else:
            branches += len(re.findall(r"\b(if|for|while|case|catch)\b|&&|\|\||\?", text))
    return branches


def features(con, t):
    spec = len((t["brief"] or "") + (t["note"] or ""))
    for c in core.jl(t["ctx"]):
        spec += len(v3.extract(c))
    asserts, heavy = _check_score(con, t["id"])
    return spec / 400.0, asserts, heavy, _code_score(t)


SIZE_UNITS = {"S": 1, "M": 2, "L": 4}  # the size a plan gave the task (planning phase)


def units(con, t):
    size = t["size"] if "size" in t.keys() else None
    if size in SIZE_UNITS:
        return float(SIZE_UNITS[size])
    s, a, h, b = features(con, t)
    return round(1 + s + 0.15 * a + 3 * h + 0.1 * b, 2)


def history(con):
    """Real seconds per task from the board's log; a batch's time is shared by estimated units."""
    tasks = core.all_tasks(con)
    claims = {}
    for r in con.execute("SELECT task, actor, ts FROM events WHERE kind='claim' ORDER BY id"):
        claims[r["task"]] = (r["actor"], r["ts"])
    subs = {}
    for r in con.execute("SELECT task, ts FROM events WHERE kind='submit' ORDER BY id"):
        subs.setdefault(r["task"], r["ts"])
    groups = {}
    for tid, (actor, ts) in claims.items():
        if tid in subs and tid in tasks:
            groups.setdefault((actor, int(ts)), []).append(tid)
    out = []
    for (actor, ts), ids in groups.items():
        total = max(subs[i] for i in ids) - ts
        us = {i: units(con, tasks[i]) for i in ids}
        for i in ids:
            out.append((i, us[i], max(total * us[i] / sum(us.values()), 1)))
    return out


def secs_per_unit(con):
    h = [secs / u for _, u, secs in history(con) if u > 0]
    if len(h) < 3:
        return SECS_PER_UNIT
    h.sort()
    return h[len(h) // 2]  # the median: robust against one odd task


def estimate(con, t, spu=None):
    return units(con, t) * (spu or secs_per_unit(con))


def cmd_estimate(con, a, me):
    tasks = core.all_tasks(con)
    spu = secs_per_unit(con)
    want = (a.id or "").strip()
    mod = v3.resolve_module(con, want) if want else None
    rows = [t for t in core.sorted_tasks(tasks) if t["status"] not in ("done",) and
            (not want or t["id"] == core.norm_id(want) or (mod and t["module"] == mod))]
    print("EFFORT (1 unit = %.0f s, %s)" % (spu, "from this board's history" if len(history(con)) >= 3 else "default"))
    for t in rows:
        s, ac, h, b = features(con, t)
        print("  %-4s %-8s %5.1f units  ~%4.0f s   spec %.1f, checks %d asserts / %d heavy, code %d branches" % (
            t["id"], t["module"] or "-", units(con, t), units(con, t) * spu, s, ac, h, b))
    load = {}
    for t in rows:
        who = t["owner"] or t["for_agent"] or ("(pool)" if t["module"] == POOL else _module_agent(con, t["module"])) \
            or "(nobody)"
        load[who] = load.get(who, 0) + units(con, t)
    if load:
        print("LOAD: " + ", ".join("%s %.1f units" % kv for kv in sorted(load.items())))


def _module_agent(con, mod):
    if not mod:
        return None
    r = con.execute("SELECT agent FROM agent_modules WHERE module=? ORDER BY agent LIMIT 1", (mod,)).fetchone()
    return r["agent"] if r else None


# ------------------------------------------------------------------------------------------ balance

def cmd_balance(con, a, me):
    """Give each agent about the same effort: existing modules go whole, largest first, to the least-loaded agent;
    open tasks without a module are grouped (tasks sharing a file stay together) into one module per agent."""
    agents = [core.norm_id(x) for x in (a.agents or "").split(",") if x.strip()]
    if not agents:
        agents = sorted({r["agent"] for r in con.execute("SELECT agent FROM agent_modules")})
    if not agents:
        raise core.Refuse("say which agents: board balance --agents A1,A2")
    tasks = core.all_tasks(con)
    open_ = [t for t in tasks.values() if t["status"] in ("todo", "proposed", "claimed", "incomplete")]
    items = []  # (units, kind, name, task ids)
    mods = {}
    for t in open_:
        if t["module"] and t["module"] != POOL:
            mods.setdefault(t["module"], []).append(t)
    for m, ts in mods.items():
        items.append((sum(units(con, t) for t in ts), "module", m, [t["id"] for t in ts]))
    loose = [t for t in open_ if not t["module"] or t["module"] == POOL]
    groups = []
    for t in loose:  # tasks that share a file must go to the same agent
        files = set(core.norm_path(f) for f in core.jl(t["files"]))
        hit = [g for g in groups if g[1] & files]
        merged = ([t] + [x for g in hit for x in g[0]], files.union(*[g[1] for g in hit]) if hit else files)
        groups = [g for g in groups if g not in hit] + [merged]
    for ts, files in groups:
        items.append((sum(units(con, t) for t in ts), "tasks", ",".join(sorted(files)), [t["id"] for t in ts]))
    items.sort(key=lambda x: -x[0])
    load = {ag: 0.0 for ag in agents}
    plan = {ag: [] for ag in agents}
    for it in items:
        ag = min(agents, key=lambda x: (load[x], x))
        load[ag] += it[0]
        plan[ag].append(it)
    for ag in agents:
        print("%s  %.1f units  %s" % (ag, load[ag], "; ".join(
            "%s %s (%s)" % (k, n if k == "module" else "+".join(ids), "+".join(ids)) if k == "module" else
            "tasks %s" % "+".join(ids) for _, k, n, ids in plan[ag]) or "-"))
    if not a.apply:
        print("(a plan only: board balance --agents %s --apply --as owner applies it)" % ",".join(agents))
        print("To leave it as it is: do nothing")
        return
    v3.require_owner(me, "board balance --apply")
    with core.tx(con):
        for ag in agents:
            mine = [it for it in plan[ag] if it[1] == "tasks"]
            if mine:
                name = "W-" + ag
                paths = sorted({p for _, _, n, _ in mine for p in n.split(",") if p})
                con.execute("INSERT OR REPLACE INTO modules(name, paths, created) VALUES(?,?,?)", (name, json.dumps(paths), time.time()))
                for _, _, _, ids in mine:
                    for i in ids:
                        con.execute("UPDATE tasks SET module=? WHERE id=?", (name, i))
                con.execute("INSERT OR REPLACE INTO agent_modules(agent, module) VALUES(?,?)", (ag, name))
            for _, k, n, _ in plan[ag]:
                if k == "module":
                    con.execute("DELETE FROM agent_modules WHERE module=? AND agent != ?", (n, ag))
                    con.execute("INSERT OR REPLACE INTO agent_modules(agent, module) VALUES(?,?)", (ag, n))
    print("Applied.")


def team(con):
    """The agents the work is shared between: the owner names them once with `board setting agents A1,A2` (the board
    cannot know how many agents will come; guessing from who was seen recently would let a passing check-in split the
    work)."""
    return [core.norm_id(x) for x in (v3.setting(con, "agents", "") or "").split(",") if x.strip()]


POOL = "POOL"  # the module of work not dealt yet: nobody claims it; the board deals it round by round
ROUNDS = float(os.environ.get("BOARD_ROUNDS", "2"))  # a round is 1/(ROUNDS x agents) of the work still open


def _files(t):
    return set(core.norm_path(f) for f in core.jl(t["files"]))


def _groups(con, ts):
    """Pool tasks that share a file or need one another stay together (one agent, one module: a submitted task
    already counts for the next one in its module); largest first."""
    groups = []
    for t in ts:
        files = _files(t)
        hit = [g for g in groups if g[1] & files or any(t["id"] in core.jl(x["needs"]) or x["id"] in core.jl(t["needs"])
                                                         for x in g[0])]
        merged = ([x for g in hit for x in g[0]] + [t], files.union(*[g[1] for g in hit]) if hit else files)
        groups = [g for g in groups if not any(g is h for h in hit)] + [merged]
    return sorted(((sum(units(con, t) for t in ts), ts, fs) for ts, fs in groups), key=lambda x: (-x[0], x[1][0]["n"]))


def _bound_to(tasks, ts, fs, mod_of):
    """The one team agent a pool group belongs with: its module holds unfinished work the group needs or whose files
    it shares. None when there is no such agent (or more than one)."""
    ids = {t["id"] for t in ts}
    needs = {d for t in ts for d in core.jl(t["needs"])} - ids
    hits = {ag for ag, m in mod_of.items() if m for x in tasks.values()
            if x["module"] == m and x["status"] != "done" and (x["id"] in needs or _files(x) & fs)}
    return hits.pop() if len(hits) == 1 else None


def auto_balance(con):
    """On by default (`board setting auto_balance off` stops it). Work is dealt in rounds, because no estimate made
    from text knows how long code takes to write: tasks nobody owns yet (no module, not started) wait in the pool,
    and every team agent with nothing left to write gets the next round, largest tasks first, into its own module:
    about 1/(2 x agents) of the work still open. A round nobody has started yet is topped up to that size as the
    owner adds tasks. Whoever finishes first takes more, and a module is reviewed once, after its last round.
    Dependencies: tasks that need one another or share a file are dealt together; a task that needs (or shares a file
    with) unfinished work of one agent goes only to that agent; and work that can start now is dealt before work
    that waits. Started work and existing assignments never move; file locks work as before (a task is claimed only
    while nobody else holds its files)."""
    agents = team(con)
    with core.tx(con):
        if v3.setting(con, "auto_balance", "on") == "off" or len(agents) < 2:
            con.execute("UPDATE tasks SET module=NULL WHERE module=? AND status='todo'", (POOL,))  # release it
            return
        tasks = core.all_tasks(con)
        loose = [t for t in tasks.values() if t["status"] == "todo" and not t["for_agent"]
                 and (not t["module"] or t["module"] == POOL)]
        if not loose:
            return
        for t in loose:
            if t["module"] != POOL:
                con.execute("UPDATE tasks SET module=? WHERE id=?", (POOL, t["id"]))
        mod_of = {ag: v3.agent_module(con, ag) for ag in agents}
        team_mods = {m for m in mod_of.values() if m}
        open_units = sum(units(con, t) for t in tasks.values()
                         if t["module"] in team_mods and t["status"] in ("todo", "claimed", "incomplete"))
        pool = [(u, ts, fs, _bound_to(tasks, ts, fs, mod_of)) for u, ts, fs in _groups(con, sorted(loose, key=lambda t: t["n"]))]
        ready = {t["id"] for t in core.pick_ready(tasks)}
        gave = {}
        for ag in agents:
            mine = [t for t in tasks.values() if mod_of[ag] and t["module"] == mod_of[ag]]
            if any(t["status"] in ("claimed", "incomplete", "testing") for t in mine):
                continue  # writing its round (or being reviewed): the next round comes when it is done
            if any(t["status"] not in ("todo",) for t in mine) and not v3.alive(con, ag):
                continue  # gone quiet after a round: the pool waits for agents that are here
            if not pool:
                break
            share = (open_units + sum(g[0] for g in pool)) / (ROUNDS * len(agents))
            have = sum(units(con, t) for t in mine if t["status"] == "todo" and t["id"] in ready)  # blocked work waits
            if have >= share:
                continue
            name = mod_of[ag] or "W-" + ag
            row = con.execute("SELECT paths FROM modules WHERE name=?", (name,)).fetchone()
            paths = set(core.jl(row["paths"]) if row else [])
            mine_ids = {t["id"] for t in mine}

            def can_start(g):  # everything it needs outside the group is done, or is this agent's own work
                ids = {t["id"] for t in g[1]}
                return all(d in ids or d in mine_ids or tasks.get(d) is None or tasks[d]["status"] == "done"
                           for t in g[1] for d in core.jl(t["needs"]))
            for g in sorted([g for g in pool if g[3] in (None, ag)], key=lambda g: 0 if can_start(g) else 1):
                if have >= share:
                    break
                u, ts, fs, _ = g
                if have and have + u / 2 > share:
                    continue  # more than half of it would not fit this round
                pool = [x for x in pool if x is not g]
                have += u
                open_units += u
                paths |= fs
                for t in ts:
                    con.execute("UPDATE tasks SET module=? WHERE id=?", (name, t["id"]))
                    gave.setdefault(ag, []).append(t["id"])
                    mine_ids.add(t["id"])
            if ag not in gave:
                continue  # nothing fitted (the rest belongs with another agent)
            con.execute("INSERT OR REPLACE INTO modules(name, paths, created) VALUES(?,?,?)",
                        (name, json.dumps(sorted(paths)), time.time()))
            con.execute("INSERT OR REPLACE INTO agent_modules(agent, module) VALUES(?,?)", (ag, name))
            mod_of[ag] = name
        if gave:
            core.add_event(con, "board", "auto_balance", "", gave=gave, pool=sum(len(g[1]) for g in pool))


# ----------------------------------------------------------------------------------- split suggestions

def idle_agents(con, me):
    tasks = core.all_tasks(con)
    seen = core.seen_map(con)
    now = time.time()
    return sorted(ag for ag, ts in seen.items() if ag not in (me, "owner") and now - (ts or 0) <= IDLE_SECONDS
                  and not core.active_task(tasks, ag))


def split_hint(con, me):
    """At most one suggestion per task: it runs at SPLIT_FACTOR x its estimate and another agent is idle."""
    if not me or me == "owner":
        return
    now = time.time()
    for t in core.sorted_tasks(core.all_tasks(con)):
        if t["status"] != "claimed" or t["owner"] != me or t["split_of"]:
            continue
        ran, est = now - (t["claimed_at"] or now), estimate(con, t)
        if ran < max(SPLIT_MIN, SPLIT_FACTOR * est):
            continue
        idle = idle_agents(con, me)
        if not idle or con.execute("SELECT 1 FROM events WHERE kind='split_hint' AND task=?", (t["id"],)).fetchone():
            continue
        last = con.execute("SELECT rc FROM check_runs WHERE task=? AND ts>=? ORDER BY id DESC LIMIT 1",
                           (t["id"], t["claimed_at"] or 0)).fetchone()
        if last and last["rc"] == 0:
            continue  # it already passes: nothing left to split
        with core.tx(con):
            core.add_event(con, "board", "split_hint", t["id"], to=me, idle=idle[0], ran=int(ran), est=int(est))
        print("SPLIT? %s has run %d s against an estimate of %d s, and %s is free. If parts of it are independent and "
              "you have not started them: board split %s --piece \"files=a.py;provides=f\" --piece \"files=b.py;"
              "provides=g\" (the first piece stays yours). Otherwise ignore this." % (t["id"], ran, est, idle[0], t["id"]))
        return  # at most one suggestion per command


# ---------------------------------------------------------------------------------------------- split

def _piece(spec):
    d = {"files": [], "provides": [], "uses": []}
    for part in spec.split(";"):
        k, _, v = part.partition("=")
        k = k.strip().lower()
        if k not in d:
            raise core.Refuse("a piece looks like \"files=a.py,b.py;provides=f,g;uses=h\" (unknown field %r)" % k)
        d[k] = [x.strip() for x in v.split(",") if x.strip()]
    d["files"] = [core.norm_path(f) for f in d["files"]]
    return d


def cmd_split(con, a, me):
    pieces = [_piece(p) for p in (a.piece or [])]
    tid = core.norm_id(a.id)
    with core.tx(con):
        tasks = core.all_tasks(con)
        t = core.need_task(tasks, tid)
        if t["status"] != "claimed" or (t["owner"] != me and me != "owner"):
            raise core.Refuse("only the agent working on %s can split it" % tid)
        if len(pieces) < 2:
            raise core.Refuse("give at least two pieces: --piece \"files=...;provides=...\" --piece ...")
        parent = sorted(core.norm_path(f) for f in core.jl(t["files"]))
        allf = [f for p in pieces for f in p["files"]]
        if any(not p["files"] for p in pieces):
            raise core.Refuse("every piece needs its own files")
        if len(allf) != len(set(allf)):
            raise core.Refuse("two pieces share a file; pieces must not share files")
        if sorted(allf) != parent:
            raise core.Refuse("the pieces must cover exactly %s's files (%s)" % (tid, ", ".join(parent)))
        for i, p in enumerate(pieces):
            others = {x for j, q in enumerate(pieces) if j != i for x in q["provides"]}
            bad = sorted(set(p["uses"]) & others)
            if bad:
                raise core.Refuse("the pieces are not independent: piece %d uses %s from another piece" % (i + 1, ", ".join(bad)))
        for p in pieces[1:]:
            for f in p["files"]:
                full = os.path.join(core.ROOT, f)
                if os.path.exists(full) and os.path.getmtime(full) > (t["claimed_at"] or 0):
                    raise core.Refuse("%s was already changed since the claim; only unstarted parts can go to another agent" % f)
        to = core.norm_id(a.to) if a.to else (idle_agents(con, me) or [None])[0]
        if not to or to == me:
            raise core.Refuse("no other agent is free; name one with --to A2")
        n = con.execute("SELECT COALESCE(MAX(n),0) FROM tasks").fetchone()[0]
        made = []
        for p in pieces[1:]:
            n += 1
            nid = "T%d" % n
            title = "%s part: %s" % (tid, ", ".join(p["provides"]) or ", ".join(p["files"]))
            brief = ("Part of %s, split by %s. Write only %s%s. It must not use the other parts.\n%s" % (
                tid, me, ", ".join(p["files"]), ("; provide " + ", ".join(p["provides"])) if p["provides"] else "",
                t["brief"] or ""))[:2000]
            con.execute("INSERT INTO tasks(id,n,title,note,needs,files,status,created_by,created_at,module,brief,ctx,"
                        "split_of,for_agent) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (nid, n, title, "", "[]", json.dumps(p["files"]), "todo", me, time.time(), t["module"], brief,
                         t["ctx"], tid, to))
            core.add_event(con, me, "split", nid, parent=tid, to=to)
            made.append((nid, p["files"]))
        con.execute("UPDATE tasks SET files=? WHERE id=?", (json.dumps(pieces[0]["files"]), tid))
    print("Split %s: you keep %s; %s." % (tid, ", ".join(pieces[0]["files"]),
                                          "; ".join("%s (%s) goes to %s" % (i, ", ".join(f), to) for i, f in made)))
    print("  %s's approved checks run on the combined result once every part is submitted." % tid)


def children(con, tid):
    return [r["id"] for r in con.execute("SELECT id FROM tasks WHERE split_of=?", (tid,))]


def parts_ready(con, tid):
    st = core.all_tasks(con)
    return all(st[c]["status"] in ("review", "testing", "passed", "done") for c in children(con, tid))


def _imports(path):
    full = os.path.join(core.ROOT, path)
    try:
        text = open(full, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return set()
    names = set()
    if path.endswith(".py"):
        try:
            for n in ast.walk(ast.parse(text)):
                if isinstance(n, ast.Import):
                    names |= {x.name.split(".")[-1] for x in n.names}
                elif isinstance(n, ast.ImportFrom) and n.module:
                    names.add(n.module.split(".")[-1])
        except (SyntaxError, RecursionError, MemoryError, ValueError):  # agent-written file: never crash the check
            pass
    else:
        names |= {os.path.splitext(os.path.basename(m))[0] for m in re.findall(r"require\(\s*['\"]([^'\"]+)", text)}
        names |= {os.path.splitext(os.path.basename(m))[0] for m in re.findall(r"from\s+['\"]([^'\"]+)", text)}
    return names


def independence_problem(con, t):
    """A part of a split may not import a sibling part's files (checked on the real code at submit)."""
    root = t["split_of"] or (t["id"] if children(con, t["id"]) else None)
    if not root:
        return None
    tasks = core.all_tasks(con)
    family = [root] + children(con, root)
    mine = core.jl(t["files"])
    others = {os.path.splitext(os.path.basename(f))[0]: x for x in family if x != t["id"] for f in core.jl(tasks[x]["files"])}
    for f in mine:
        hit = sorted(_imports(f) & set(others))
        if hit:
            return "%s imports %s, which belongs to %s: parts of a split must stay independent" % (f, hit[0], others[hit[0]])
    return None


# ------------------------------------------------------------------------------------------- board try

def cmd_try(con, a, me):
    """Run your own task's approved checks through the board (instead of running them by hand): same result, and
    the board can add a note in the same output, for example a split suggestion."""
    tasks = core.all_tasks(con)
    raw = (a.id or "").strip()
    mod = v3.resolve_module(con, raw) if raw and core.norm_id(raw) not in tasks else None
    ids = [t["id"] for t in core.sorted_tasks(tasks) if t["status"] == "claimed" and t["owner"] == me and
           (not raw or t["id"] == core.norm_id(raw) or (mod and t["module"] == mod))]
    if not ids:
        raise core.Refuse("you hold no such task")
    failed = total = 0
    for tid in ids:
        if children(con, tid) and not parts_ready(con, tid):
            print("%s: its checks run once every split part is submitted" % tid)
            continue
        f, n, lines = v3.run_checks(con, tid, me)
        failed, total = failed + f, total + n
        for line in lines:
            print("%s %s" % (tid, line))
        if not n:
            print("%s: no approved automatic checks" % tid)
    print("%d of %d checks failed" % (failed, total) if failed else "all %d checks passed" % total)
    split_hint(con, me)


def register(sub, cmd):
    core.AGENT_CMDS.update({"try", "split"})
    cmd("try", cmd_try, "run your task's approved checks through the board").add_argument("id", nargs="?", default="")
    cmd("estimate", cmd_estimate, "effort of open tasks and the load per agent").add_argument("id", nargs="?", default="")
    sp = cmd("balance", cmd_balance, "spread the open work evenly over the agents (owner applies)")
    sp.add_argument("--agents", default="")
    sp.add_argument("--apply", action="store_true")
    sp = cmd("split", cmd_split, "split an overrunning task into independent pieces")
    sp.add_argument("id")
    sp.add_argument("--piece", action="append", default=[], help='"files=a.py;provides=f;uses=g" (repeat)')
    sp.add_argument("--to", default="", help="agent for the other pieces (default: a free one)")
