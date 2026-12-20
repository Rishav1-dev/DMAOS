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
PRIOR_TASKS = 3     # the default seconds per unit counts as this many finished tasks
SPREAD_TASKS = 5    # finished tasks needed before the board trusts its own spread (how far tasks run over)
QUICK_SECONDS = 1   # a task submitted sooner than this after its claim is left out of the history (fast agents
#                     finish small tasks in 2-5 s; a cut-off of 5 s would drop most real timings)
IDLE_SECONDS = 30                                                        # an agent seen this recently, with no task
KEEP_TASKS = 40     # reset-board keeps finished tasks' speed; the next board starts from the last this many
KEPT_WEIGHT = 1     # ... and that kept speed counts as this many of the new board's own finished tasks
# (replay of 46 batches on 11 old boards: starting each board from the 12 s default missed by 3.25x
# typically, 9 in 10 within 8.1x; starting from the kept speed missed by 1.41x, 9 in 10 within 2.5x)


def migrate(con):
    have = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    for col in ("split_of", "for_agent", "planned"):  # planned: the planned tasks a module claim holds (JSON)
        if col not in have:
            try:
                con.execute("ALTER TABLE tasks ADD COLUMN %s TEXT" % col)
            except Exception:
                pass
    con.execute("CREATE TABLE IF NOT EXISTS speed_history(id INTEGER PRIMARY KEY, ts REAL, units REAL, secs REAL, "
                "x TEXT, title TEXT)")  # reset-board does not clear it


def keep_history(con):
    """Called by reset-board before it clears the tasks: keep each finished task's units and real seconds."""
    tasks = core.all_tasks(con)
    rows = history(con)
    for tid, u, secs in rows:
        con.execute("INSERT INTO speed_history(ts, units, secs, x, title) VALUES(?,?,?,?,?)",
                    (time.time(), u, secs, json.dumps(_x(con, tasks[tid])), tasks[tid]["title"]))
    return len(rows)


def kept_rates(con):
    """Seconds per unit of the last KEEP_TASKS tasks kept from earlier boards, sorted."""
    try:
        rows = con.execute("SELECT units, secs FROM speed_history ORDER BY id DESC LIMIT ?", (KEEP_TASKS,)).fetchall()
    except Exception:  # an old board without the table
        return []
    return sorted(r["secs"] / r["units"] for r in rows if r["units"] and r["units"] > 0)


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


SIZE_UNITS = {"S": 1, "M": 2, "L": 4, "XL": 8}  # the size a plan, or whoever added the task, gave it
W_FORMULA = [1, 1, 0.15, 3, 0.1, 1]  # the formula as weights of _x: 1, spec, asserts, heavy, branches, size


def planned(t):
    """The planned tasks a module claim holds: [{id, title, files, needs, size, about, spec}], [] for other tasks."""
    return core.jl(t["planned"]) if "planned" in t.keys() and t["planned"] else []


def load(parts):
    """The work in planned tasks, as units: their sizes' measured time ratios added up. 2026-12-18, bench run 10d:
    a module counted as one L (48 s) whatever it held; its six modules took 8 to 17 s for each of these units."""
    return round(sum(SIZE_SCALE.get(p.get("size"), SIZE_SCALE["M"]) for p in parts), 1)


def _x(con, t):
    if planned(t):
        return [0, 0, 0, 0, 0, load(planned(t))]
    size = t["size"] if "size" in t.keys() else None
    if size in SIZE_UNITS:
        return [0, 0, 0, 0, 0, SIZE_UNITS[size]]
    s, a, h, b = features(con, t)
    return [1, s, a, h, b, 0]


def formula_units(con, t):
    """The board's formula: 1 + spec/400 + 0.15 x asserts + 3 x heavy + 0.1 x branches, or the task's size."""
    return round(sum(w * v for w, v in zip(W_FORMULA, _x(con, t))), 2)


def units(con, t):
    """Effort in units of secs_per_unit. The formula, unless weights fitted to this board predict better (model)."""
    w, spu = model(con)[:2]
    tp = three_point(con, t)
    if tp:  # once fitted, dealing works in the three-point mean (expected seconds), in units of spu
        return round(tp[1] / spu, 2)
    if not w:
        return formula_units(con, t)
    return round(max(sum(a * b for a, b in zip(w, _x(con, t))), 0.25 * spu) / spu, 2)


def history(con):
    """Real seconds per task from the board's log; a batch's time is shared by estimated units."""
    tasks = core.all_tasks(con)
    claims = {}
    for r in con.execute("SELECT task, actor, ts FROM events WHERE kind='claim' ORDER BY id"):
        claims[r["task"]] = (r["actor"], r["ts"])
    subs = {}
    for r in con.execute("SELECT task, ts FROM events WHERE kind IN ('submit','written') ORDER BY id"):
        subs.setdefault(r["task"], r["ts"])
    groups, start = {}, {}
    for tid, (actor, ts) in claims.items():
        if tid in subs and tid in tasks:
            groups.setdefault((actor, int(ts)), []).append(tid)  # one claim of a batch: same agent, same second
            start[(actor, int(ts))] = min(ts, start.get((actor, int(ts)), ts))
    out = []
    for key, ids in groups.items():
        total = max(subs[i] for i in ids) - start[key]  # from the real claim time, not the second it fell in
        if total < QUICK_SECONDS:
            continue  # submitted within a second of the claim: written before it, so it says nothing about time
        us = {i: formula_units(con, tasks[i]) for i in ids}
        for i in ids:
            out.append((i, us[i], max(total * us[i] / sum(us.values()), 1)))
    return out


def _rates(con):
    return sorted(secs / u for _, u, secs in history(con) if u > 0)


RUN_FLOOR_SECONDS = 60  # a batch running at least this long sets a floor under the unit


def batch_key(t):
    """The claimed batch a task belongs to (same agent, same second), or None when it is not running."""
    return (t["owner"], int(t["claimed_at"])) if t["status"] == "claimed" and t["claimed_at"] and t["owner"] else None


_LOWS = {}


def _running_lows(con):
    """{batch: ran/units} for batches that have run RUN_FLOOR_SECONDS, of agents that are here (cached 2 s)."""
    now = time.time()
    hit = _LOWS.get(id(con))
    if hit and now - hit[0] < 2:
        return hit[1]
    groups = {}
    for t in core.all_tasks(con).values():
        k = batch_key(t)
        if k:
            groups.setdefault(k, []).append(t)
    lows = {}
    for k, ts in groups.items():
        ran = now - min(t["claimed_at"] for t in ts)
        u = sum(formula_units(con, t) for t in ts)
        if ran >= RUN_FLOOR_SECONDS and u > 0 and v3.alive(con, k[0].split(".")[0]):
            lows[k] = ran / u
    _LOWS.clear()
    _LOWS[id(con)] = (now, lows)
    return lows


def running_floor(con, exclude=None):
    """The least the unit can be, from work still running: a batch claimed `ran` seconds ago holding `u` units has
    already taken ran/u per unit. The median over batches of agents that are here (a dropped agent's batch says
    nothing), once a batch has run RUN_FLOOR_SECONDS; 0 when there is none. A new kind of task (bigger than the kept
    history knows) raises the unit this way before the first one finishes. A batch never raises its own estimate
    (exclude it), or it could never count as overrunning."""
    lows = sorted(v for k, v in _running_lows(con).items() if k != exclude)
    return lows[len(lows) // 2] if lows else 0


def secs_per_unit(con, rates=None, live=True, exclude=None):
    """The median seconds per unit of this board's finished tasks (robust against one odd task), blended with the
    default while there are few: the default counts as PRIOR_TASKS finished tasks. Never below a quarter of the
    default, because tasks that finish in a second say nothing about real work."""
    r = _rates(con) if rates is None else rates
    kept = kept_rates(con)
    prior, weight = (kept[len(kept) // 2], KEPT_WEIGHT) if kept else (SECS_PER_UNIT, PRIOR_TASKS)
    if not r:
        blend = max(prior, SECS_PER_UNIT / 4) if kept else SECS_PER_UNIT
    else:
        blend = max((weight * prior + len(r) * r[len(r) // 2]) / (weight + len(r)), SECS_PER_UNIT / 4)
    return max(blend, running_floor(con, exclude)) if live else blend


def overrun_factor(con, rates=None):
    """How far past its estimate a task may run before it counts as overrunning: what 9 in 10 of this board's
    finished tasks stayed within (actual/estimate, at least 1.5x, at most 4x) once SPREAD_TASKS have finished;
    SPLIT_FACTOR before that, or whenever BOARD_SPLIT_FACTOR is set."""
    r = _rates(con) if rates is None else rates
    if len(r) < SPREAD_TASKS:
        r = sorted(r + kept_rates(con))  # too few of its own yet: the kept tasks of earlier boards fill in
    if "BOARD_SPLIT_FACTOR" in os.environ or len(r) < SPREAD_TASKS:
        return SPLIT_FACTOR
    p90 = r[min(len(r) - 1, int(math.ceil(0.9 * len(r))) - 1)]
    return min(max(p90 / r[len(r) // 2], 1.5), 4.0)


FIT_TASKS = 8  # finished tasks needed before weights are fitted to this board


def _solve(a, b):
    """Gaussian elimination with partial pivoting; a is n x n (small)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-12:
            return None
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def _fit(rows, spu):
    """Weights in seconds for rows of (x, secs): least squares pulled towards the formula (W_FORMULA x spu), as
    strongly as PRIOR_TASKS tasks would pull, so a few tasks only nudge it and many tasks decide it."""
    k = len(W_FORMULA)
    w0 = [w * spu for w in W_FORMULA]
    lam = [PRIOR_TASKS * max(sum(x[j] ** 2 for x, _ in rows) / max(len(rows), 1), 1e-3) for j in range(k)]
    a = [[sum(x[i] * x[j] for x, _ in rows) + (lam[i] if i == j else 0) for j in range(k)] for i in range(k)]
    b = [sum(x[i] * s for x, s in rows) + lam[i] * w0[i] for i in range(k)]
    return _solve(a, b) or w0


def _ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for q in range(i, j + 1):
            r[order[q]] = (i + j) / 2.0
        i = j + 1
    return r


def _spearman(a, b):
    if len(a) < 3:
        return None
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    sab = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    sa, sb = sum((x - ma) ** 2 for x in ra) ** .5, sum((y - mb) ** 2 for y in rb) ** .5
    return sab / (sa * sb) if sa and sb else None


def _score(pred, actual):
    """(typical error in s = median absolute error, share within 30% of the actual, rank match)."""
    err = sorted(abs(p - y) for p, y in zip(pred, actual))
    within = sum(1 for p, y in zip(pred, actual) if abs(p - y) <= 0.3 * y) / len(actual)
    return err[len(err) // 2], within, _spearman(pred, actual)


_MODEL = {}


def model(con):
    """(fitted weights or None, secs_per_unit, report). On this board's finished tasks, each one is predicted from the
    others: by the formula, by weights fitted to the others, and by the median time (the baseline any estimate must
    beat). The fitted weights are used only once FIT_TASKS tasks have finished and their typical error is at least
    10% below the formula's."""
    key = (id(con), con.execute("SELECT COALESCE(MAX(id), 0) FROM events WHERE kind IN ('claim','submit')").fetchone()[0])
    if key in _MODEL:
        return _MODEL[key]
    tasks = core.all_tasks(con)
    h = [(tasks[i], u, s) for i, u, s in history(con)]
    rates = sorted(s / u for _, u, s in h if u > 0)
    spu = secs_per_unit(con, rates, live=False)
    out = (None, spu, {"n": len(h)})
    if len(h) >= FIT_TASKS:
        rows = [(_x(con, t), s, u) for t, u, s in h]
        pf, pw, pm, actual = [], [], [], []
        for i, (x, s, u) in enumerate(rows):
            rest = rows[:i] + rows[i + 1:]
            spu_i = secs_per_unit(con, sorted(r[1] / r[2] for r in rest if r[2] > 0), live=False)
            w = _fit([(r[0], r[1]) for r in rest], spu_i)
            pf.append(u * spu_i)
            pw.append(max(sum(a * b for a, b in zip(w, x)), 0.25 * spu_i))
            secs = sorted(r[1] for r in rest)
            pm.append(secs[len(secs) // 2])
            actual.append(s)
        rep = {"n": len(h), "formula": _score(pf, actual), "fitted": _score(pw, actual),
               "median": _score(pm, actual)[:2] + (None,)}  # a constant guess ranks nothing
        use = rep["fitted"][0] < 0.9 * rep["formula"][0]
        rep["use"] = "fitted" if use else "formula"
        out = (_fit([(r[0], r[1]) for r in rows], spu) if use else None, spu, rep)
    _MODEL.clear()
    _MODEL[key] = out
    return out


# ---------------------------------------------- three-point estimate
# Task times are a fixed per-task floor plus a long-tailed (log-normal) part. Fitted on log(time - floor) with the
# task's size as one input, an offline replay gave typical misses of 1.28x and 9-in-10 times
# that held for 88% of tasks (today's units x median: 3.4x the real times). Sizes it has not seen yet scale by
# SIZE_SCALE, the time ratios measured on past tasks, until the board's own tasks say otherwise.
FLOOR_SECONDS = 2.0
SIZE_SCALE = {"S": 1.0, "M": 2.4, "L": 9.5, "XL": 22.0}
Z90 = 1.2816
_THREE = {}


def _lx(con, t):
    """Inputs of the three-point model: 1, log spec, log asserts, log files, has a size, log of its size scale."""
    s, a, _, _ = features(con, t)
    size = t["size"] if "size" in t.keys() else None
    scale = load(planned(t)) or SIZE_SCALE.get(size)
    return [1.0, math.log(1 + s), math.log(1 + a), math.log(max(len(core.jl(t["files"])), 1)),
            1.0 if scale else 0.0, math.log(scale) if scale else 0.0]


# Pulled towards: time grows with the spec as the formula has it (1 + spec/400) and with the measured size scale;
# the rest towards nothing. A board whose finished tasks never varied in an input keeps exactly this weight for it.
PRIOR_W = [0, 1.0, 0, 0, 0, 1.0]
MODULE_CAUTION = 3  # a module's correction counts as this many tasks with no correction (3 was best in a replay)
MODULE_CAP = 1.0    # ... and no one task pulls it by more than e^1 = 2.7x, so one lucky task barely moves it


def _ridge(rows):
    """Weights for rows of (x, y), each one pulled towards PRIOR_W as strongly as one task would (not the intercept)."""
    k = len(PRIOR_W)
    a = [[sum(x[i] * x[j] for x, _ in rows) + (1.0 if i == j and i else 0) for j in range(k)] for i in range(k)]
    b = [sum(x[i] * y for x, y in rows) + (PRIOR_W[i] if i else 0) for i in range(k)]
    return _solve(a, b)


def three_point(con, t):
    """(median, mean, 9-in-10) seconds for a task, or None before FIT_TASKS tasks have finished on this board."""
    key = (id(con), con.execute("SELECT COALESCE(MAX(id), 0) FROM events WHERE kind IN ('claim','submit')").fetchone()[0])
    if key not in _THREE:
        tasks = core.all_tasks(con)
        done = [(tasks[i], s) for i, _, s in history(con)]
        rows = [(_lx(con, d), math.log(max(s - FLOOR_SECONDS, 0.2))) for d, s in done]
        fit = None
        if len(rows) >= FIT_TASKS:
            w = _ridge(rows)
            if w:
                res = [y - sum(p * q for p, q in zip(w, x)) for x, y in rows]
                mean = sum(res) / len(res)
                by_mod = {}
                for (d, _), r in zip(done, res):  # the module correction
                    if d["module"] and d["module"] != POOL:
                        by_mod.setdefault(d["module"], []).append(max(min(r, MODULE_CAP), -MODULE_CAP))
                fit = (w, (sum((r - mean) ** 2 for r in res) / len(res)) ** .5,
                       {k: sum(v) / (len(v) + MODULE_CAUTION) for k, v in by_mod.items()})
        _THREE.clear()
        _THREE[key] = fit
    fit = _THREE[key]
    if not fit:
        return None
    w, sd, mods = fit
    m = sum(p * q for p, q in zip(w, _lx(con, t))) + mods.get(t["module"], 0.0)
    return (FLOOR_SECONDS + math.exp(m), FLOOR_SECONDS + math.exp(m + sd * sd / 2),
            FLOOR_SECONDS + math.exp(m + Z90 * sd))


def time_left(con, t, spu, factor, now):
    """Seconds of work a task still holds: its estimate, less the time it has run once claimed. Past its estimate,
    up to what 9 in 10 tasks stayed within; never less than a tenth of the estimate."""
    tp = three_point(con, t)
    if tp:  # its mean, then up to its own 9-in-10 time
        if t["status"] != "claimed" or not t["claimed_at"]:
            return tp[1]
        ran = now - t["claimed_at"]
        return max((tp[1] if ran < tp[1] else tp[2]) - ran, 0.1 * tp[1])
    if t["status"] != "claimed" or not t["claimed_at"]:
        return units(con, t) * spu
    est = units(con, t) * secs_per_unit(con, exclude=batch_key(t))  # its own running time does not raise it
    ran = now - t["claimed_at"]
    return max((est if ran < est else factor * est) - ran, 0.1 * est)


def estimate(con, t, spu=None):
    return units(con, t) * (spu or secs_per_unit(con, exclude=batch_key(t)))


def cmd_estimate(con, a, me):
    tasks = core.all_tasks(con)
    spu = secs_per_unit(con)
    want = (a.id or "").strip()
    mod = v3.resolve_module(con, want) if want else None
    rows = [t for t in core.sorted_tasks(tasks) if t["status"] not in ("done",) and
            (not want or t["id"] == core.norm_id(want) or (mod and t["module"] == mod))]
    rates = _rates(con)
    w, _, rep = model(con)
    if getattr(a, "accuracy", False):
        return print_accuracy(rep)
    kept = len(kept_rates(con))
    if kept:
        src = "from %s%d task%s kept from earlier boards" % ("%d finished tasks and " % len(rates) if rates else "", kept,
                                                                "" if kept == 1 else "s")
    else:
        src = "from %d finished tasks and the %.0f s default" % (len(rates), SECS_PER_UNIT) if rates else "default"
    if spu > secs_per_unit(con, rates, live=False):
        src += "; work still running shows at least %.0f s" % spu
    print("EFFORT (1 unit = %.0f s, %s%s%s)" % (
        spu, src,
        "; 9 in 10 took at most %.1fx their estimate" % overrun_factor(con, rates) if len(rates) >= SPREAD_TASKS else "",
        "; sizes fitted to this board (board estimate --accuracy)" if w else ""))
    for t in rows:
        s, ac, h, b = features(con, t)
        tp = three_point(con, t)
        print("  %-4s %-8s %5.1f units  ~%4.0f s%s   spec %.1f, checks %d asserts / %d heavy, code %d branches" % (
            t["id"], t["module"] or "-", units(con, t), tp[0] if tp else estimate(con, t),
            " (9 in 10 within %.0f s)" % tp[2] if tp else "", s, ac, h, b))
    load = {}
    for t in rows:
        who = t["owner"] or t["for_agent"] or ("(pool)" if t["module"] == POOL else _module_agent(con, t["module"])) \
            or "(nobody)"
        load[who] = load.get(who, 0) + units(con, t)
    if load:
        print("LOAD: " + ", ".join("%s %.1f units" % kv for kv in sorted(load.items())))


def print_accuracy(rep):
    n = rep["n"]
    if "formula" not in rep:
        print("ESTIMATE ACCURACY: %d finished task(s) so far; it needs %d finished tasks to compare the board formula, "
              "weights fitted to this board and the median. The board formula is in use." % (n, FIT_TASKS))
        return
    print("ESTIMATE ACCURACY on %d finished tasks (each predicted from the others):" % n)
    print("  %-24s %14s %11s %11s" % ("", "typical error", "within 30%", "rank match"))
    for key, label in (("formula", "board formula"), ("fitted", "fitted to this board"), ("median", "every task = median")):
        err, within, rho = rep[key]
        print("  %-24s %12.0f s %10.0f%% %11s%s" % (label, err, 100 * within, "-" if rho is None else "%+.2f" % rho,
                                                   "   <- in use" if rep.get("use") == key else ""))
    if rep["formula"][0] >= rep["median"][0] and rep["fitted"][0] >= rep["median"][0]:
        print("  Neither beats the median: on this board the task text says little about how long a task takes.")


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
MIN_ROUND_SECONDS = float(os.environ.get("BOARD_MIN_ROUND_SECONDS", "30"))  # ... but never less than this much work
JOIN_SECONDS = float(os.environ.get("BOARD_JOIN_SECONDS", "40"))  # start-up of an agent that has had no work yet


def _files(t):
    return set(core.norm_path(f) for f in core.jl(t["files"]))


def _groups(con, ts):
    """Pool tasks that share a file or need one another stay together (one agent, one module, done in order: a need
    is met once it is merged); largest first."""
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
    Who takes part: the pool is laid out, largest first, on whichever agent would finish each piece first, counting
    the time each agent still needs for the work it holds (its estimates less the time already run) and JOIN_SECONDS
    of start-up for an agent that has had no work yet. Agents that this gives nothing to wait; if it gives
    everything to one agent, that agent takes all of it at once. So a small job stays with one agent (the others
    still review it), a quick task next to a long one goes to a second agent, and new work goes to a free agent
    when the busy one would take longer, but waits for one about to finish. A round is never smaller than
    MIN_ROUND_SECONDS of work.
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
        rates = _rates(con)
        spu, factor, now = secs_per_unit(con, rates), overrun_factor(con, rates), time.time()
        min_u = MIN_ROUND_SECONDS / spu
        gave = {}

        def held(ag):
            return [t for t in tasks.values() if mod_of[ag] and t["module"] == mod_of[ag]]

        def free_in(ag):  # seconds until the agent could start something new
            mine = held(ag)
            if not mine:
                return JOIN_SECONDS  # never had work: its start-up
            s = sum(time_left(con, t, spu, factor, now) for t in mine if t["status"] in ("todo", "claimed", "incomplete"))
            return s + (JOIN_SECONDS if any(t["status"] == "testing" for t in mine) else 0)  # about one review
        here = [ag for ag in agents if not (any(t["status"] != "todo" for t in held(ag)) and not v3.alive(con, ag))]
        free = {ag: free_in(ag) for ag in here}
        if here and not any(held(ag) for ag in here):
            free[here[0]] = 0  # someone has to start: the start-up counts only for an extra agent
        takers = set()
        for g in pool:  # largest first, each to whoever would finish it first
            fit = [x for x in free if g[3] in (None, x)]
            if fit:
                x = min(fit, key=lambda x: free[x] + g[0] * spu)
                free[x] += g[0] * spu
                takers.add(x)
        for ag in agents:
            mine = held(ag)
            if any(t["status"] in ("claimed", "incomplete", "testing") for t in mine):
                continue  # writing its round (or being reviewed): the next round comes when it is done
            if ag not in here:
                continue  # gone quiet after a round: the pool waits for agents that are here
            if not pool:
                break
            if ag not in takers:
                continue  # another agent would finish the work sooner, start-up included
            share = max((open_units + sum(g[0] for g in pool)) / (ROUNDS * len(agents)), min_u)
            if takers == {ag} and not any(t["status"] in ("todo", "claimed", "incomplete")
                                          for x in agents if x != ag for t in held(x)):
                share = float("inf")  # the only agent working, and nobody would finish any of it sooner: all at once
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
    """At most one suggestion per task: it runs past what 9 in 10 of this board's tasks stayed within
    (overrun_factor x its estimate) and another agent is idle."""
    if not me or me == "owner":
        return
    now = time.time()
    for t in core.sorted_tasks(core.all_tasks(con)):
        if t["status"] != "claimed" or t["owner"] != me or t["split_of"]:
            continue
        ran, est, tp = now - (t["claimed_at"] or now), estimate(con, t), three_point(con, t)
        if tp:
            est = tp[0]  # the median the brief showed
        if ran < max(SPLIT_MIN, tp[2] if tp else overrun_factor(con) * est):  # past its 9-in-10 time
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

def halves(t):
    """The files of a task as two lists that can be written apart, or None. A module claim is cut between its planned
    tasks, where neither side needs the other; another task between its files, each with its own test."""
    files, parts = core.jl(t["files"]), planned(t)
    if parts:
        items = [([f for f in p["files"] if f in files], load([p]), {p["id"]} | set(p["needs"])) for p in parts]
    else:
        items = [([f], 1, {re.sub(r"^test_|_test$|\.(test|spec)$", "", _stem(f))}) for f in files]
    groups = []  # what needs each other, or shares a file, stays together
    for fs, work, ties in items:
        ties = set(ties) | set(fs)
        for g in [g for g in groups if g[2] & ties]:
            groups.remove(g)
            fs, work, ties = g[0] + [f for f in fs if f not in g[0]], g[1] + work, g[2] | ties
        groups.append((fs, work, ties))
    groups = [g for g in groups if g[0]]
    if len(groups) < 2:
        return None
    piles = [[[], 0], [[], 0]]
    for fs, work, _ in sorted(groups, key=lambda g: -g[1]):
        pile = min(piles, key=lambda p: p[1])
        pile[0] += fs
        pile[1] += work
    piles[0][0] += [f for f in files if f not in piles[0][0] + piles[1][0]]
    one, two = ([f for f in files if f in p[0]] for p in piles)
    return (one, two) if files[0] in one else (two, one)


def _give(con, t, pieces):
    """A split module claim: (brief lines, spec, planned JSON) for each piece, from the planned tasks it got."""
    out = []
    for p in pieces:
        mine = [x for x in planned(t) if set(x["files"]) & set(p["files"])]
        out.append(("\n".join("- %s %s: %s" % (x["id"], x["title"], x["about"]) for x in mine),
                    "\n\n".join(dict.fromkeys(x["spec"] for x in mine if x["spec"])), json.dumps(mine)))
    return out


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


def soonest_free(con, me):
    """The agent of another family, here now, that would be free first (by the time its held work still needs)."""
    here = v3.others_here(con, me)[0]
    if not here:
        return None
    tasks = core.all_tasks(con)
    rates = _rates(con)
    spu, factor, now = secs_per_unit(con, rates), overrun_factor(con, rates), time.time()

    def left(ag):
        mod = v3.agent_module(con, ag)
        return sum(time_left(con, t, spu, factor, now) for t in tasks.values()
                   if t["status"] in ("todo", "claimed", "incomplete") and
                   (t["owner"] == ag or t["for_agent"] == ag or (mod and t["module"] == mod and not t["owner"])))
    return min(here, key=lambda ag: (left(ag), ag))


def _names(cmd, files):
    """The files a check command names, by path or else by file name alone (discover('tests', 'test_a.py'))."""
    def said(x):
        return re.search(r"(?<![\w.-])%s(?![\w-])" % re.escape(x), cmd)
    return ({f for f in files if said(f)} or {f for f in files if said(os.path.basename(f))}
            or {f for f in files if "/" in f and said(os.path.splitext(f)[0].replace("/", "."))})  # from pkg.mod import x


def _move_checks(con, tid, nid, files, every):
    """A check that names only a split piece's files goes with the piece. It stayed with the parent before: the piece
    was submitted unchecked, the parent could not pass its broken test, and its agent could not review the piece while
    still on the parent, so both agents stood still (2026-12-18, bench run 10e)."""
    for r in con.execute("SELECT n, cmd FROM checks WHERE task=? AND cmd != ''", (tid,)).fetchall():
        named = _names(r["cmd"], every)
        if named and named <= set(files):
            con.execute("UPDATE checks SET task=? WHERE task=? AND n=?", (nid, tid, r["n"]))


def cmd_split(con, a, me):
    pieces = [_piece(p) for p in (a.piece or [])]
    tid = core.norm_id(a.id)
    with core.tx(con):
        tasks = core.all_tasks(con)
        t = core.need_task(tasks, tid)
        if t["status"] != "claimed" or (t["owner"] != me and me != "owner"):
            raise core.Refuse("only the agent working on %s can split it" % tid)
        if core.unmet(t, tasks):
            raise core.Refuse("%s is written before its needs have passed, so it stays in one piece" % tid)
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
        to = core.norm_id(a.to) if a.to else (idle_agents(con, me) or [None])[0] or soonest_free(con, me)
        if not to or to == me:
            raise core.Refuse("no other agent is here; name one with --to A2")
        n = con.execute("SELECT COALESCE(MAX(n),0) FROM tasks").fetchone()[0]
        made = []
        parts = _give(con, t, pieces) if planned(t) else [(t["brief"] or "", t["spec"] or "", None)] * len(pieces)
        for p, (text, spec, inner) in zip(pieces[1:], parts[1:]):
            n += 1
            nid = "T%d" % n
            title = "%s part: %s" % (tid, ", ".join(p["provides"]) or ", ".join(p["files"]))
            brief = ("Part of %s, split by %s. Write only %s%s. It must not use the other parts.\n%s" % (
                tid, me, ", ".join(p["files"]), ("; provide " + ", ".join(p["provides"])) if p["provides"] else "",
                text))[:6000]
            con.execute("INSERT INTO tasks(id,n,title,note,needs,files,status,created_by,created_at,module,brief,ctx,"
                        "split_of,for_agent,spec,planned) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (nid, n, title, "", "[]", json.dumps(p["files"]), "todo", me, time.time(), t["module"], brief,
                         t["ctx"], tid, to, spec, inner))
            _move_checks(con, tid, nid, p["files"], parent)
            core.add_event(con, me, "split", nid, parent=tid, to=to)
            made.append((nid, p["files"]))
        con.execute("UPDATE tasks SET files=? WHERE id=?", (json.dumps(pieces[0]["files"]), tid))
        if planned(t):
            con.execute("UPDATE tasks SET brief=?, spec=?, planned=? WHERE id=?",
                        ("Build every part listed here, then submit once (the rest of the module was split off):\n" + parts[0][0],
                         parts[0][1], parts[0][2], tid))
    print("Split %s: you keep %s; %s." % (tid, ", ".join(pieces[0]["files"]),
                                          "; ".join("%s (%s) goes to %s" % (i, ", ".join(f), to) for i, f in made)))
    print("  A check on one piece's files runs when that piece is submitted; %s's other approved checks run on the "
          "combined result once every part is submitted." % tid)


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
                elif isinstance(n, ast.ImportFrom):
                    if n.module:
                        names.add(n.module.split(".")[-1])
                    names |= {x.name for x in n.names}  # from pkg import mod, from . import mod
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


def _stem(path):
    """The name code imports a file by: combat.py -> combat, pkg/__init__.py -> pkg."""
    base = os.path.splitext(os.path.basename(path))[0]
    return os.path.basename(os.path.dirname(path)) if base == "__init__" else base


class Blocked(str):
    """A dependency problem that passes by itself: t can go on once that task is done."""
    task = None


def _blocked(task, text):
    out = Blocked(text)
    out.task = task
    return out


def dependency_problem(con, t, batch=()):
    """A dependency nobody wrote down: t imports a file that another, unfinished task makes. t's code would be tested
    and merged without that file (the test copy holds main and t's own files only), so the board refuses at submit.
    A file a done task already made is in main, so a rework of it (a request) blocks no importer.
    Not counted: done tasks, the batch submitted with t, and split siblings (independence_problem). A task of t's own
    module still in review counts too (2026-12-09): it is not in main until it passes."""
    tasks = core.all_tasks(con)
    root = t["split_of"] or t["id"]
    skip = {t["id"], root} | set(children(con, root)) | set(batch)
    mine = core.jl(t["files"])
    own = {_stem(f) for f in mine}
    in_main = {_stem(f) for x in tasks.values() if x["status"] == "done" for f in core.jl(x["files"])}
    makers = {}
    for x in core.sorted_tasks(tasks):
        if x["id"] in skip or x["status"] == "done":
            continue
        for f in core.jl(x["files"]):
            if _stem(f) not in own and _stem(f) not in in_main:  # a rework of a file main has already blocks no one
                makers.setdefault(_stem(f), x)
    for f in mine:
        hit = sorted(_imports(f) & set(makers))
        if not hit:
            continue
        x = makers[hit[0]]
        loop = _import_circle(t["id"], x, own, makers)
        if len(loop) == 2:
            back = sorted(set().union(*[_imports(g) for g in core.jl(x["files"])]) & own)
            return ("%s imports %s, which %s makes, and %s imports %s back: the two tasks import each other, so neither "
                    "can go first. Nothing was submitted. Tell the owner to join %s and %s into one task."
                    % (f, hit[0], x["id"], x["id"], back[0], t["id"], x["id"]))
        if loop:
            return ("%s import one another in a circle (%s), so none of them can go first. Nothing was submitted. "
                    "Tell the owner to join %s and %s into one task."
                    % (", ".join(loop), " -> ".join(loop + [loop[0]]), ", ".join(loop[:-1]), loop[-1]))
        if x["status"] == "todo" and not core.unmet(x, tasks):
            return _blocked(x["id"], "%s imports %s, which %s makes, and nobody has taken %s yet. Nothing was submitted: "
                            "your code would be tested and merged without it. Take it first: board release %s, then "
                            "board claim %s." % (f, hit[0], x["id"], x["id"], t["id"], x["id"]))
        return _blocked(x["id"], "%s imports %s, which %s makes (%s, not merged yet). Nothing was submitted: your code "
                        "would be tested and merged without it. Wait for %s to be done (board wait), then submit again."
                        % (f, hit[0], x["id"], core.state_of(x, tasks).lower(), x["id"]))
    return None


def _import_circle(tid, x, own, makers):
    """[tid, x, ...] when x's files lead back to tid's through unfinished tasks' imports (a circle of any length:
    none of them can be merged first), else []. Shortest circle first."""
    prev, queue = {x["id"]: None}, [x]
    by_id = {m["id"]: m for m in makers.values()}
    while queue:
        y = queue.pop(0)
        imports = set().union(*[_imports(g) for g in core.jl(y["files"])])
        if imports & own:
            path, cur = [], y["id"]
            while cur:
                path.append(cur)
                cur = prev[cur]
            return [tid] + path[::-1]
        for z in sorted({makers[s]["id"] for s in imports & set(makers)} - set(prev)):
            prev[z] = y["id"]
            queue.append(by_id[z])
    return []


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
    sp = cmd("estimate", cmd_estimate, "effort of open tasks and the load per agent")
    sp.add_argument("id", nargs="?", default="")
    sp.add_argument("--accuracy", action="store_true",
                    help="how well the estimates have predicted this board's finished tasks")
    sp = cmd("balance", cmd_balance, "spread the open work evenly over the agents (owner applies)")
    sp.add_argument("--agents", default="")
    sp.add_argument("--apply", action="store_true")
    sp = cmd("split", cmd_split, "split a task into independent pieces (offered at claim for a hard task, or when one overruns)")
    sp.add_argument("id")
    sp.add_argument("--piece", action="append", default=[], help='"files=a.py;provides=f;uses=g" (repeat)')
    sp.add_argument("--to", default="", help="agent for the other pieces (default: a free one)")
