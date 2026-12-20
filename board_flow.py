"""board_flow - the work flow: offers and the next step, claims, adding tasks, modules, settings, and task briefs
(`board brief`, `board edit`).
MIT License (see LICENSE).
"""

import argparse
import board_git as gitmod
import board_again
import board_early
import board_fresh
import board_runtest
import board_map
import board_plan as plan
import board_project as project
import json
import os
import re
import sys
import time
import board_checks
import board_review
import board_rounds
import board_who
from board_who import (CAP, FULL_STATUS, WAITING, agent_module, alive, alone_hint, others_here, quiet, require_owner,
    setting, trunc)

core = None      # the running board module (board.py), set by board_v3.connect
extra = None     # board_extra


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
    if not items:  # nothing is ready: a module whose needs are still being built can be written already
        items = [("early", t) for t in board_early.startable(con, tasks) if mine(t) and not goes_back(t)]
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
    tag = (" [module %s]" % t["module"]) if kind == "cross" else " (its needs are still being built)" if kind == "early" else ""
    return 'start %s "%s"%s%s' % (t["id"], title, tag, " (check it again)" if t["recheck"] else
                                  " (it failed its test: fix it)" if t["fix_by"] else "")


def take(con, me, kind, t):
    if kind == "test" and t["module"]:
        board_review.module_test(con, me, t["module"])
    elif kind == "test":
        core.cmd_test(con, argparse.Namespace(id=t["id"], force=False), me)
        board_review.review_sheet(con, me, [t["id"]], None)
    elif kind == "start" and t["module"] and t["module"] == agent_module(con, me):
        board_rounds.batch_claim(con, me, t["module"])
    else:
        core.cmd_claim(con, argparse.Namespace(id=t["id"], ignore_files=False), me)
        extra.after_claim(con, me)
        board_review.show_brief(con, me, t["id"])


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
                  "board pass %s --close%s --wait  or  board fail %s%s --reason \"...\" --wait" % (
                      what, what, board_runtest.pass_hint(con, board_review.targets(con, core.all_tasks(con), what, me)[0]), what, " --tasks T.." if t["module"] else ""))
        elif len(board_rounds.mine_claimed(con, me)) > 1:
            ids = board_rounds.mine_claimed(con, me)
            print("CONTINUE: you have %s of module %s. Do not ask the owner. Write them all, then submit them together: "
                  "board submit %s --wait --result \"one line\" (submit runs every check first; if one fails it says "
                  "which and nothing is submitted)" % (", ".join(ids), t["module"], t["module"]))
        elif core.unmet(t, core.all_tasks(con)):
            print("CONTINUE: you are on %s, before the work it needs has passed. Do not ask the owner and do not wait: "
                  "write all its files in one call, then board submit %s --wait --result \"one line\" (no checks yet: it "
                  "waits, and you get other work)." % (t["id"], t["id"]))
        else:
            n = len(core.jl(t["files"]))
            fresh = n > 1 and not con.execute("SELECT 1 FROM events WHERE task=? AND kind='submit'", (t["id"],)).fetchone()
            print("CONTINUE: you are on %s. Do not ask the owner. %s, then board submit it --wait (submit runs "
                  "every check first; if one fails it says which and nothing is submitted). When you stop, tell the "
                  "owner one line only, for example: 'T1 done'." % (
                      t["id"], "Write all %d files in one call (do not write and try file by file: "
                               "every step re-reads this whole conversation)" % n if fresh else "Work it"))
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
    board_again.sweep(con)
    board_early.check_waiting(con, me)
    if board_fresh.label_only(con, me):
        print("Your review is done. Answer in one line and stop: you take no other work.")
        return
    plan.auto_balance(con)
    board_fresh.ask(con, me)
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
            for line in board_checks.check_alerts(con) + project.owner_footer(con) + gitmod.footer(con):
                print(line)
    return run


def wrap_claim(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        raw = getattr(a, "id", None)
        if raw and core.norm_id(raw) not in tasks and board_review.resolve_module(con, raw):
            mod = board_review.resolve_module(con, raw)
            if agent_module(con, me) not in (None, mod) and me != "owner":
                raise core.Refuse("module %s is not yours (yours is %s)" % (mod, agent_module(con, me)))
            return board_rounds.batch_claim(con, me, mod)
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
            board_review.show_brief(con, me, mine["id"])
    return run


def patch_after_claim():
    def after_claim(con, me):
        mine = core.active_task(core.all_tasks(con), me)
        if mine and mine["fix_by"]:
            with core.tx(con):
                con.execute("UPDATE tasks SET fix_by=NULL WHERE id=?", (mine["id"],))
    core.add_hook("after_claim", after_claim)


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
    defaults = {"cross_module": "off", "auto_balance": "on", "agents": "", "claim_unit": board_who.claim_unit(con),
                "early_start": board_early.default(con), "run_test": "on", "fresh_review": "on" if board_fresh.on(con) else "off",
                "review_again": board_again.default(con),
                "review_example": "on" if board_who.claim_unit(con) == "module" else "off"}
    if not a.value:
        print("%s = %s" % (a.key, setting(con, a.key, defaults.get(a.key, "off")) or "(not set)"))
        return
    require_owner(me, "board setting")
    ok = (a.key in ("cross_module", "auto_balance", "early_start", "run_test", "review_example", "fresh_review", "review_again") and a.value in ("on", "off")) or a.key == "agents" \
        or (a.key == "claim_unit" and a.value in ("module", "task"))  # 2026-12-17: module claims (bench run 10)
    if not ok:
        raise core.Refuse("settings: cross_module on|off, auto_balance on|off, agents A1,A2,..., claim_unit module|task, "
                          "early_start on|off, run_test on|off, review_example on|off, fresh_review on|off, review_again on|off")
    value = ",".join(core.norm_id(x) for x in a.value.split(",") if x.strip()) if a.key == "agents" else a.value
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (a.key, value))
    print("%s = %s" % (a.key, value))
    if a.key in ("agents", "auto_balance"):
        plan.auto_balance(con)


# ============================================================== step 3: task briefs

def extract(spec, cap=2600):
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
    if t["status"] != "claimed" or t["owner"] != me or t["split_of"] or len(files) < 2 or \
            core.unmet(t, core.all_tasks(con)):
        return None
    here = others_here(con, me)[0]
    if not here:
        return None
    for f in files:
        full = os.path.join(core.ROOT, f)
        if os.path.exists(full) and os.path.getmtime(full) > (t["claimed_at"] or 0):
            return None  # already started
    cut = plan.halves(t)
    if not cut:
        return None
    if plan.planned(t):  # a module claim (2026-12-18): cut between planned tasks that do not need each other
        tasks = core.all_tasks(con)
        if any(x["status"] == "todo" and not x["owner"] and not core.unmet(x, tasks) for x in tasks.values()):
            return None  # the others have a module of their own to take
        return ("SPLIT IT? %s is hard (about %d s), and no other module can start until something is finished. These two "
                "halves do not need each other, so split it now, before you start, or %s waits for you: board split %s "
                "--piece \"files=%s\" --piece \"files=%s\" (the first piece stays yours)." % (
                    t["id"], round(est), ", ".join(here), t["id"], ",".join(cut[0]), ",".join(cut[1])))
    return ("SPLIT IT? %s is hard (about %d s) and %s %s here. If its files can be written apart, split it now, before "
            "you start: board split %s --piece \"files=%s;provides=...\" --piece \"files=%s;provides=...\" (the first "
            "piece stays yours, the rest go to whoever is free first; a piece that uses another piece's work cannot "
            "go). Otherwise just start." % (t["id"], round(est), ", ".join(here), "is" if len(here) == 1 else "are",
                                           t["id"], ",".join(cut[0]), ",".join(cut[1])))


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
        out.append("goal: " + trunc(goal, 6000))  # 2026-12-18: a module's checklist (was 700)
    part = ((t["spec"] if "spec" in t.keys() else "") or "").strip()
    if part and t["status"] != "done":  # the planner's copy of the spec parts this task needs
        out.append("spec (the parts of the owner's spec this task needs; the whole spec: board plan spec --full):")
        out.extend("  " + ln for ln in part.splitlines())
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
    if t["recheck"] and t["status"] != "done":
        out += t["recheck"].splitlines()
    if t["status"] in ("todo", "claimed") and board_early.on(con):
        out += board_early.brief_lines(t, tasks)
    if t["status"] != "done":
        out += board_map.for_brief(con, t, tasks)  # 2026-12-18: names and inputs of the code it builds on
    for r in con.execute("SELECT n, text, cmd, approved FROM checks WHERE task=? ORDER BY n", (t["id"],)):
        out.append("check %d [%s]%s %s" % (r["n"], "auto" if r["cmd"] else "manual", "" if r["approved"] else " DRAFT", trunc(r["text"], 600 if " => " in r["text"] else 140)))
    last = con.execute("SELECT n, file, line, excerpt FROM failures WHERE task=? ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
    if last:
        out.append("last failure: %s at %s%s: %s" % ("check %s" % last["n"] if (last["n"] or 0) > 0 else "run", last["file"] or "?",
                                                           (":%d" % last["line"]) if last["line"] else "", trunc(last["excerpt"], 200)))
    for spec in core.jl(t["ctx"]):
        out.append("--- %s" % spec)
        out.append(extract(spec))
    text = "\n".join(out)
    # 2026-12-18 (bench run 10b): 5000 cut every module's spec parts, and an agent then read the whole spec.
    # A brief now holds a module (the planner caps each task's spec part); the MCP server pages past 30000 (board more).
    cap = 60000
    print(text if len(text) <= cap else text[:cap] + "\n... (brief capped at %d characters)" % cap)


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


FAIL_HEAD = re.compile(r"^(FAIL|ERROR): \S")
RULE = re.compile(r"^(=|-){20,}\s*$")


def failure_block(text, max_lines=14, cap=1500):
    """2026-12-17: the first failing test of a unittest run (its name, traceback and assertion), so the agent fixes
    it without running the tests again. Empty when the output names no failing test."""
    lines = text.splitlines()
    heads = [i for i, l in enumerate(lines) if FAIL_HEAD.match(l)]
    if not heads:
        return []
    out = [lines[heads[0]]]
    for l in lines[heads[0] + 1:]:
        if RULE.match(l):
            if len(out) > 1:
                break
            continue
        if l.strip():
            out.append(l.rstrip())
    if len(out) > max_lines:
        out = out[:2] + ["..."] + out[-(max_lines - 3):]
    if len(heads) > 1:
        out.append("(%d more failing test%s)" % (len(heads) - 1, "" if len(heads) == 2 else "s"))
    text = "\n".join(out)
    return (text if len(text) <= cap else text[:cap] + " ...").splitlines()


def tail_excerpt(text, cap=300):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return " | ".join(lines[-3:])[-cap:]
