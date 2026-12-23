"""board_rounds - a module's round after the work: submit and done, the reviewer's own copy (`review-shell`,
`review-status`), passing or failing a whole module, `board wait`, and batch claim / submit.
MIT License (see LICENSE).
"""

import argparse
import board_git as gitmod
import board_plan as plan
import board_project as project
import json
import os
import sqlite3
import subprocess
import time
import board_checks
import board_again
import board_early
import board_flow
import board_fresh
import board_review
import board_runtest
from board_who import alive, alone_hint, quiet

core = None      # the running board module (board.py), set by board_v3.connect
extra = None     # board_extra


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
    att = board_review.attest_for(getattr(a, "attest", ""), ids)
    for tid in ids:
        t = tasks[tid]
        if t["status"] != "testing" or t["reviewer"] != me:
            raise core.Refuse("%s is %s, not under your review" % (tid, core.state_of(t, tasks).lower()))
        probs = board_review.pass_problems(con, t, att[tid], mod is None)
        if probs:
            raise core.Refuse("; ".join(probs))
    board_runtest.prove(con, me, ids, mod, getattr(a, "example", None))
    for tid in ids:
        quiet(core.cmd_pass, con, argparse.Namespace(
            id=tid, force=False, note=getattr(a, "note", "") or "",
            missing=lambda t: board_review.pass_problems(con, t, att[t["id"]], mod is None)), me)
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
    board_flow.chain(con, me)


def fail_module(con, a, me, mod):
    tasks = core.all_tasks(con)
    ids, _ = board_review.targets(con, tasks, mod, me)
    named = [core.norm_id(x) for x in (getattr(a, "tasks", "") or "").split(",") if x.strip()]
    if not named:
        raise core.Refuse('name the failing tasks: board fail %s --tasks T3,T5 --reason "what is wrong"' % mod)
    wrong = [x for x in named if x not in ids]
    if wrong:
        raise core.Refuse("%s not under your review in module %s (under review: %s)" % (", ".join(wrong), mod, ", ".join(ids)))
    rest = [x for x in ids if x not in named]
    att = board_review.attest_for(getattr(a, "attest", ""), rest)
    for tid in rest:  # everything is checked before anything changes
        probs = board_review.pass_problems(con, tasks[tid], att[tid], False)
        if probs:
            raise core.Refuse("the tasks you do not fail pass: " + "; ".join(probs))
    gitmod.forget(con, mod)
    one = board_checks.wrap_fail(core.cmd_fail, modules=False)
    for tid in named:
        ns = argparse.Namespace(id=tid, reason=getattr(a, "reason", "") or "", force=False, note="",
                                check=getattr(a, "check", 0) if len(named) == 1 else 0,
                                at=getattr(a, "at", "") if len(named) == 1 else "",
                                excerpt=getattr(a, "excerpt", "") if len(named) == 1 else "")
        quiet(one, con, ns, me)
    print("FAILED %s: back to %s with your reason." % (", ".join(named), ", ".join(sorted({tasks[x]["owner"] for x in named}))))
    for tid in named:
        hit = [x["id"] for x in core.sorted_tasks(tasks) if x["status"] == "written" and tid in core.jl(x["needs"])]
        if hit:
            print(board_early.flag_line(hit, tid))
    if rest:
        for tid in rest:
            quiet(core.cmd_pass, con, argparse.Namespace(id=tid, force=False, note=""), me)
        print("PASSED %s." % ", ".join(rest))
        if gitmod.enabled():
            print("  They are pushed with module %s once %s pass." % (mod, ", ".join(named)))
            board_flow.chain(con, me)
            return
        if getattr(a, "close", False):
            close_tasks(con, me, rest, "passed review by %s" % me)
            return
        print('  Push them, then: board done %s --result "pushed <short hash>"' % mod)
    board_flow.chain(con, me)


def waits_for(t, tasks):
    """The open tasks of t's module that a passed t waits for: with git on, a partly failed module ships as one."""
    if not gitmod.enabled() or not t["module"] or t["status"] != "passed":
        return []
    return [x["id"] for x in core.sorted_tasks(tasks)
            if x["module"] == t["module"] and x["id"] != t["id"] and x["status"] not in ("passed", "done")]


def parked(t, tasks):
    """2026-12-17 (bench run 9): a passed task waiting for its module is not its reviewer's current work. Counting it
    kept the reviewer from reviewing the module again, and the only way out, board done, closed it unshipped.
    2026-12-22: the same for one whose push waits for the owner. The board pushes inside the pass itself, so after it a
    passed task is nobody's current work."""
    return gitmod.enabled() and t["status"] == "passed"


def wrap_done(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        mod = None if core.norm_id(a.id) in tasks else board_review.resolve_module(con, a.id)
        tid = core.norm_id(a.id)
        if not mod and tid in tasks and waits_for(tasks[tid], tasks):
            raise core.Refuse("%s passed review and goes to the main copy with module %s at the module's next pass: "
                              "nothing to finish now (board wait)" % (tid, tasks[tid]["module"]))
        if gitmod.enabled() and me != "owner" and (tasks[tid]["status"] == "passed" if tid in tasks else any(
                t["module"] == mod and t["status"] == "passed" for t in tasks.values())):  # done here: never on GitHub
            raise core.Refuse("%s passed, and its push waits for the owner (board push list). The board finishes it after "
                              "the push: nothing to do for you (board wait)" % (tid if tid in tasks else mod))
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
        if not t and board_review.resolve_module(con, a.id):
            return batch_submit(con, a, me, board_review.resolve_module(con, a.id))
        if t and t["status"] == "claimed" and t["owner"] == me and not (me == "owner" and getattr(a, "force", False)):
            need = board_early.must_wait(con, t)
            if need:
                board_early.park(con, a, me, tid, need)
                board_flow.chain(con, me)
                return
            prob = plan.independence_problem(con, t)
            prob = prob or plan.dependency_problem(con, t)
            if prob:
                raise core.Refuse(prob)
            if plan.children(con, tid) and not plan.parts_ready(con, tid):
                print("checks of %s run once every split part is submitted; it waits for review until then" % tid)
                return orig(con, a, me)
            failed, total, lines = board_checks.run_checks(con, tid, me)
            if failed:
                for line in lines:
                    print(line)
                plan.split_hint(con, me)
                if lines[0].startswith("run test FAIL"):
                    raise core.Refuse("%s does not run, so nothing was submitted. Fix it and submit again. (If only this "
                                      "machine is the cause, tell the owner: board setting run_test off)" % tid)
                raise core.Refuse("%d of %d checks of %s failed. Fix it and submit again. If a check contradicts the "
                                  "spec, do not bend your code to it: board check dispute %s %s \"why\""
                                  % (failed, total, tid, tid, board_checks.first_failed(con, tid) or "N"))
            for line in lines:
                if not line.startswith("check "):
                    print(line)
            if total:
                print("checks: %d of %d passed (run by the board)" % (total, total))
        orig(con, a, me)
    return run


def cmd_wait(con, a, me):
    """Blocks until there is something for this agent (or nothing is left at all), then hands it over. One command
    instead of a polling loop; it keeps the agent marked alive while it waits."""
    if not me or me == "owner":
        raise core.Refuse("board wait is for agents: board wait --as A1")
    if board_fresh.label_only(con, me) and not core.active_task(core.all_tasks(con), me):
        print("Your review is done. Answer in one line and stop: you take no other work.")
        return
    if project.phase(con) == "planning" and not project.wait_planning(con, a, me):
        return
    if not core.active_task(core.all_tasks(con), me) and project.request_for(con, me):
        return  # the gate printed the owner's request: plan it now instead of waiting
    plan.auto_balance(con)
    if not core.active_task(core.all_tasks(con), me) and not board_flow.offers(con, me)[0]:
        hint = alone_hint(con, me)
        last = con.execute("SELECT detail FROM events WHERE kind='alone_hint' AND actor=? ORDER BY id DESC LIMIT 1",
                           (me,)).fetchone()
        if hint and (not last or json.loads(last["detail"] or "{}").get("text") != hint):
            with core.tx(con):  # said once at once, instead of waiting minutes for an agent who is away
                core.add_event(con, me, "alone_hint", "", text=hint)
            print(hint)
            return
    limit = a.timeout or board_review.WAIT_SECONDS
    t0 = last_sweep = time.time()
    held = None  # my task, while a check of it waits for the owner's decision
    while True:
        tasks = core.all_tasks(con)
        mine = core.active_task(tasks, me)
        if mine and mine["id"] in board_checks.disputed_tasks(con):
            held = mine["id"]
            if time.time() - t0 >= limit:
                print("The owner has not decided yet about %s's check. Run board wait again." % held)
                return
            time.sleep(2)
            con.execute("UPDATE agents SET last_seen=? WHERE name=?", (time.time(), me))
            continue
        if held and mine and mine["id"] == held:
            print("The owner decided on your dispute (%s). See the checks: board check list %s. Then submit again: "
                  "board submit %s --result \"...\" --wait" % (held, held, held))
            return
        if mine:
            break
        req = project.request_for(con, me)
        if req:
            print(project.request_banner(req))
            return
        board_again.sweep(con)
        board_early.check_waiting(con, me)
        if board_fresh.ask(con, me):
            print("Then run board wait again: it hands you your next work.")
            return
        items, _, _ = board_flow.offers(con, me)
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
    mine = core.active_task(tasks, me)
    if mine:  # 2026-12-17 (bench run 9): this printed nothing, and a fresh session called board wait six times
        if getattr(a, "chained", False):  # after submit/pass/fail --wait the brief is already printed above
            print("Next: you are on %s." % mine["id"])
        else:
            work_in_hand(con, me, mine)
        return
    board_flow.next_step(con, me)


def work_in_hand(con, me, t):
    """What an agent already holds, said at once: its own task (with the brief) or the review it is in."""
    if t["status"] == "claimed":
        print("YOU ARE ON %s: finish it, then: board submit %s --how \"...\" --result \"...\" --wait" % (t["id"], t["id"]))
        board_flow.cmd_brief(con, argparse.Namespace(id=t["id"]), me)
        return
    key = t["module"] or t["id"]
    print("YOU ARE REVIEWING %s (%s). Finish it: board pass %s --close%s --wait   or   board fail %s%s --reason \"...\""
          % (key, t["id"], key, board_runtest.pass_hint(con, [t["id"]]), key, (" --tasks " + t["id"]) if t["module"] else ""))
    print("  To see it again: board test %s" % key)


# ============================ batch work per module: fewer turns, the same rules per task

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
        board_review.show_brief(con, me, tid)
    return ids


def batch_submit(con, a, me, mod):
    """Submit every task of the module you hold, in one go. The board runs every task's approved checks first; if one
    fails, nothing is submitted."""
    ids = mine_claimed(con, me)
    tasks = core.all_tasks(con)
    ids = [i for i in ids if tasks[i]["module"] == mod]
    if not ids:
        raise core.Refuse("you hold no task of module %s" % mod)
    for tid in list(ids):
        need = [d for d in board_early.must_wait(con, tasks[tid]) if d not in ids]
        if need:
            board_early.park(con, a, me, tid, need)
            ids.remove(tid)
    if not ids:
        board_flow.chain(con, me)
        return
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
        failed, total, lines = board_checks.run_checks(con, tid, me)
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
    board_flow.chain(con, me)
