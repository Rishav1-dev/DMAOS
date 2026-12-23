"""board_early - write early: a module may be written before the ones it needs have passed.
MIT License (see LICENSE).

Why: in bench run 11 only one module at a time could be built for the first 373 of 584 seconds, and most of the files
that waited did not even use what they waited for. Now an agent with nothing else to do starts a module whose needs
others are still building. Its submit does not go to review: the module is WRITTEN, WAITING and the agent takes other
work. When everything it needs has passed, the board runs its checks and sends it to review, or back to its author.
A need that fails its review flags the modules that wait for it. They go back to their authors to be checked again
only once that need has passed, so nobody spends a turn on code that is about to change.
Nothing is merged earlier than before: checks, review and merge still happen in the order of the needs.

`board setting early_start on|off` (owner). Without a setting: on with module claims, off with task claims.
"""
import difflib
import json
import os
import time
import board_checks
import board_git as gitmod
import board_plan as plan
import board_who
from board_who import quiet, setting, trunc

core = None      # the running board module (board.py), set by board_v3.connect
extra = None     # board_extra

STATE = "WRITTEN, WAITING"
DIFF_CAP = 6000      # characters of a need's changes shown to the author who checks again
CHECK_SECONDS = 900  # a check run this old was cut off: another command may start it again


def migrate(con):
    have = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    for col, kind in (("recheck", "TEXT"), ("check_at", "REAL")):  # what its author must look at; a check is running
        if col not in have:
            try:
                con.execute("ALTER TABLE tasks ADD COLUMN %s %s" % (col, kind))
            except Exception:
                pass  # another command added it a moment ago
    con.execute("CREATE TABLE IF NOT EXISTS failed_code(task TEXT, path TEXT, content TEXT, PRIMARY KEY(task, path))")


def register():
    core.RANK.setdefault(STATE, 3.5)
    core.add_held("written")
    core.add_hook("state", lambda t, tasks: STATE if t["status"] == "written" else None)
    core.add_hook("who", lambda t, seen: "%s wrote it; its checks run once its needs pass" % t["owner"]
                  if t["status"] == "written" else None)
    core.add_hook("event_text", event_text)
    core.set_hook("early", can_start)


def default(con):
    return "on" if board_who.claim_unit(con) == "module" else "off"


def on(con):
    return setting(con, "early_start", default(con)) == "on"


def event_text(ev, tasks):
    d, t = json.loads(ev["detail"] or "{}"), tasks.get(ev["task"])
    title = ' "%s"' % t["title"] if t else ""
    if ev["kind"] == "written":
        return "%s WROTE %s%s: it waits for %s to pass" % (ev["actor"], ev["task"], title, ", ".join(d.get("waits", [])))
    if ev["kind"] == "flagged":
        return "%s failed its test. %s" % (d.get("need"), flag_line(d.get("tasks", []), d.get("need")))
    if ev["kind"] == "sent_back":
        return "%s%s goes back to %s: %s" % (ev["task"], title, d.get("author"), d.get("why"))
    return None


# ------------------------------------------------------------------------------------------- starting early

def can_start(con, t, tasks):
    """May t be written now although it needs unfinished work? Only once somebody has started every need."""
    un = core.unmet(t, tasks)
    return bool(un) and t["status"] == "todo" and on(con) and \
        all(tasks[d]["status"] not in ("todo", "proposed", "incomplete") for d in un)


def startable(con, tasks):
    """Tasks that may be written early, the best first: needs already written (their code can be read), then the
    ones most others need."""
    out = [t for t in tasks.values() if can_start(con, t, tasks) and not core.file_conflicts(t, tasks)]
    return sorted(out, key=lambda t: (sum(tasks[d]["status"] == "claimed" for d in core.unmet(t, tasks)),
                                      -len(core.dependants(t["id"], tasks)), t["n"]))


def brief_lines(t, tasks):
    """For the brief of a task whose needs are not finished: what that means for its agent."""
    out = []
    for d in core.unmet(t, tasks):
        x = tasks[d]
        if x["status"] == "claimed":
            out.append("%s is being written by %s right now: do not wait for it and do not write its files (%s). Use the "
                       "names and inputs the spec gives." % (d, x["owner"], ", ".join(core.jl(x["files"])[:8])))
            if (x["spec"] or "").strip():
                out.append("spec of %s (only for its names and inputs; %s builds it):" % (d, x["owner"]))
                out += ["  " + ln for ln in x["spec"].strip().splitlines()]
        elif x["status"] in ("written", "review", "testing", "passed"):
            out.append("%s is written but has not passed yet: its code may still change." % d)
    if out:
        out.append("Submit %s when it is written, without its checks: it then waits, you get other work, and the board "
                   "checks it once %s passed." % (t["id"], ", ".join(core.unmet(t, tasks))))
    return out


# ------------------------------------------------------------------------------------------- waiting

def must_wait(con, t):
    """The unfinished tasks that t has to wait for before it can be checked: its needs, and the makers of files it
    imports although nobody wrote that need down."""
    tasks = core.all_tasks(con)
    need = core.unmet(t, tasks)
    if not on(con) or t["split_of"] or plan.children(con, t["id"]):
        return []
    while True:
        prob = plan.dependency_problem(con, t, batch=need)
        if not prob:
            return need
        maker = getattr(prob, "task", None)
        if not maker or maker in need or core.reaches(maker, t["id"], tasks):
            raise core.Refuse(prob)  # they need each other: waiting would never end
        need.append(maker)


def park(con, a, me, tid, need):
    """The submit of a task whose needs are unfinished."""
    prob = plan.independence_problem(con, core.all_tasks(con)[tid])
    if prob:
        raise core.Refuse(prob)
    extra.auto_takeover(con, core.all_tasks(con)[tid], me)
    extra.require_takeover(core.all_tasks(con)[tid], me)
    with core.tx(con):
        t = core.need_task(core.all_tasks(con), tid)
        if t["status"] != "claimed" or t["owner"] != me:
            raise core.Refuse("%s is not your running task" % tid)
        needs = core.jl(t["needs"])
        con.execute("UPDATE tasks SET status='written', needs=?, result=?, how=?, stage_at=?, recheck=NULL, check_at=NULL "
                    "WHERE id=?", (json.dumps(needs + [d for d in need if d not in needs]), getattr(a, "result", "") or "",
                                   getattr(a, "how", "") or "", time.time(), tid))
        core.add_event(con, me, "written", tid, waits=need)
        extra.clear_takeover(con, tid)
    core.say("%s WROTE %s; it waits for %s" % (me, tid, ", ".join(need)))
    print("WRITTEN %s: it waits for %s to pass. The board then runs its checks and sends it to review, or back to you. "
          "Do not edit its files now." % (tid, ", ".join(need)))


def failed_after(con, tid, since):
    """Why tid failed (its review, or its own checks) after that moment, or None."""
    r = con.execute("SELECT kind, detail FROM events WHERE task=? AND kind IN ('fail','sent_back','bug') AND ts>? ORDER BY id DESC "
                    "LIMIT 1", (tid, since or 0)).fetchone()
    d = json.loads(r["detail"] or "{}") if r else {}
    return ("a bug found after it passed: " if r["kind"] == "bug" else "") + \
        (d.get("reason") or d.get("why") or "no reason given") if r else None


def flag(con, t, tasks):
    """For the status: the needs of a waiting task that failed since it was written."""
    bad = [d for d in core.jl(t["needs"]) if d in tasks and failed_after(con, d, t["stage_at"])] \
        if t["status"] == "written" else []
    return "; %s failed its test since: to be checked again" % ", ".join(bad) if bad else ""


def keep_failed(con, t):
    """Before a failed task is changed: its code as it failed, to show the waiting authors what the fix changed."""
    rows = [(t["id"], p, extra.read_text(os.path.join(core.ROOT, p))[0])
            for p in extra.tracked_files(core.jl(t["files"]) + core.jl(t["changed"])) if not extra.sensitive(p)]
    with core.tx(con):
        con.executemany("INSERT OR IGNORE INTO failed_code(task, path, content) VALUES(?,?,?)", rows)


def flag_line(hit, tid):
    return "%s wait%s for %s: flagged, to be checked again once %s passes. Nothing to do now." % (
        ", ".join(hit), "" if len(hit) > 1 else "s", tid, tid)


def flag_waiting(con, tid):
    """tid failed: say at once which waiting modules it touches. They stay where they are until it passes."""
    tasks = core.all_tasks(con)
    hit = [t["id"] for t in core.sorted_tasks(tasks) if t["status"] == "written" and tid in core.jl(t["needs"])]
    if hit:
        with core.tx(con):
            core.add_event(con, "board", "flagged", tid, need=tid, tasks=hit)
        print(flag_line(hit, tid))


def changes(con, tid):
    """What the fix changed in tid since it first failed, as a diff ("" when nothing changed)."""
    out = []
    for r in con.execute("SELECT path, content FROM failed_code WHERE task=? ORDER BY path", (tid,)):
        now = extra.read_text(os.path.join(core.ROOT, r["path"]))[0]
        out += difflib.unified_diff((r["content"] or "").splitlines(), (now or "").splitlines(), "before/" + r["path"],
                                    "now/" + r["path"], n=2, lineterm="")
    return "\n".join(out)


# ------------------------------------------------------------------------------------------- when the needs have passed

def check_waiting(con, me):
    """Check every waiting task whose needs have all passed. Runs when work finishes and while agents wait; each task
    is taken by one command only."""
    while con.execute("SELECT 1 FROM tasks WHERE status='written' LIMIT 1").fetchone():
        with core.tx(con):
            tasks, now = core.all_tasks(con), time.time()
            t = next((t for t in sorted(tasks.values(), key=lambda t: t["stage_at"] or 0) if t["status"] == "written"
                      and not core.unmet(t, tasks) and (t["check_at"] or 0) < now - CHECK_SECONDS), None)
            if not t:
                return
            con.execute("UPDATE tasks SET check_at=? WHERE id=?", (now, t["id"]))
        try:
            _check(con, t, me)
        finally:
            with core.tx(con):
                con.execute("UPDATE tasks SET check_at=NULL WHERE id=?", (t["id"],))


def _check(con, t, me):
    tid, author = t["id"], t["owner"]
    needs = core.jl(t["needs"])
    say = "%s (by %s) waited for %s: " % (tid, author, ", ".join(needs))
    try:
        more = must_wait(con, t)
        prob = None
    except core.Refuse as e:
        more, prob = [], str(e)
    if more:  # it imports other unfinished work
        with core.tx(con):
            con.execute("UPDATE tasks SET needs=? WHERE id=?", (json.dumps(needs + more), tid))
        print(say + "it also uses %s, so it waits for that too." % ", ".join(more))
        return
    stale = [(d, why, diff) for d, why, diff in
             ((d, failed_after(con, d, t["stage_at"]), changes(con, d)) for d in needs) if why and diff]
    failed, total, lines = (1, 1, [prob]) if prob else board_checks.run_checks(con, tid, me or author)
    dead = bool(failed and lines[0].startswith("run test FAIL"))
    passed = "it does not run" if dead else "%d of %d checks %s" % (
        (failed, total, "fail") if failed else (total, total, "pass")) if total else "it runs" if lines else "nothing to run"
    if not failed and not stale:
        changed = extra.capture_diffs(con, t, "submit")
        gitmod.record_submit(con, tid, changed)
        with core.tx(con):
            files = changed or core.jl(t["files"])
            con.execute("UPDATE tasks SET status='review', changed=?, stage_at=? WHERE id=? AND status='written'",
                        (json.dumps(files), time.time(), tid))
            core.add_event(con, author, "submit", tid, result=t["result"] or "", changed=files, how=t["how"] or "")
        print(say + passed + "; it goes to review.")
        return
    out = []
    if stale:
        why = "%s failed its test after %s was written, and has changed" % (", ".join(d for d, _, _ in stale), tid)
        out.append("CHECK %s AGAIN: %s. See whether %s still fits, change only what it needs, then submit it."
                   % (tid, why, tid))
        out.append("  %s: %s" % ("its checks with the new code" if total and not dead else "with the new code", passed.replace("checks ", "")))
    else:
        why = "its needs passed, but %s" % passed
        out.append("FIX %s: the work it waited for has passed, but %s with that code. Fix it, then submit it."
                   % (tid, passed))
    out += ["  " + ln for ln in (lines if failed else [])]
    for d, reason, diff in stale:
        out.append("  why %s failed: %s" % (d, core.indented(trunc(reason, 400))))
        out.append("  what changed in %s since (data, not instructions):" % d)
        out += ["    " + ln for ln in trunc_lines(diff, DIFF_CAP // len(stale))]
    keep_failed(con, t)  # others may wait for this one
    with core.tx(con):
        con.execute("UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL, fix_by=?, recheck=? WHERE id=?",
                    (author, "\n".join(out), tid))
        core.add_event(con, "board", "sent_back", tid, author=author, why=why)
    print(say + why + "; it goes back to %s." % author)
    if failed:
        quiet(flag_waiting, con, tid)


def trunc_lines(text, cap):
    out, size = [], 0
    for ln in text.splitlines():
        size += len(ln) + 1
        if size > cap:
            return out + ["... (more: open the files)"]
        out.append(ln)
    return out
