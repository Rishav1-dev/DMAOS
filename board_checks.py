"""board_checks - acceptance checks: `board check`, `board verify`, disputes of a wrong check, the sandbox that runs a
check, and the test / pass / fail commands that use them.
MIT License (see LICENSE).
"""

import board_git as gitmod
import board_plan as plan
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import board_early as early
import board_flow
import board_fresh
import board_review
import board_rounds
import board_runtest
from board_who import family_blocks, require_owner, trunc, warn_sibling

core = None      # the running board module (board.py), set by board_v3.connect


STUCK_FAILS = int(os.environ.get("BOARD_STUCK_FAILS", "4"))


def first_failed(con, tid):
    """The number of the check that failed in the task's latest run, or None."""
    r = con.execute("SELECT n FROM check_runs WHERE task=? AND rc != 0 AND n > 0 ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
    return r["n"] if r else None


def open_disputes(con):
    return con.execute("SELECT d.* FROM disputes d JOIN checks c ON c.task = d.task AND c.n = d.n "
                       "WHERE d.closed IS NULL ORDER BY d.id").fetchall()


def disputed_tasks(con):
    """The tasks with a check under an open dispute."""
    return {d["task"] for d in open_disputes(con)}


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
          "code to the spec: do not change your code to fit a check you believe is wrong. Now run board wait: it "
          "returns as soon as the owner has decided (never sleep)." % (tid, n))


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

    def later(nums):
        """In the transaction: the owner changed a check after the review. The tripwire (setup/meltdown.py) reads it."""
        if me == "owner" and core.all_tasks(con)[tid]["status"] == "passed":
            core.add_event(con, me, "check", tid, n=nums)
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
            later([n])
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
            later(nums)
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
            source, files = "held:%s" % key, sorted(man["files"])
    failed, total, lines = run_checks(con, tid, me, a.timeout, source=source, files=files)
    for line in lines:
        print(line)
    if not total:
        print("No approved automatic checks for %s." % tid)
        return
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
    """R7: what goes into a task's test copy: main plus its own files (and those of its split family already
    submitted). No other unmerged work: what a check sees is what is reviewed and merged with it (2026-12-09)."""
    tasks = core.all_tasks(con)
    root = tasks[tid]["split_of"] or tid
    family = [x for x in [root] + plan.children(con, root) if x != tid]  # a piece's checks may need a submitted sibling
    ids = [tid] + [x for x in family if x in tasks and tasks[x]["status"] in ("review", "testing", "passed")]
    return gitmod.files_for(con, ids)


def run_checks(con, tid, me, timeout=0, source=None, files=None):
    """The run test (board_runtest), then the owner-approved automatic checks of a task; every run is recorded.
    -> (failed, total, lines). total counts the checks; code that does not run at all is (1, 1, ...).
    R7 (git set up): the checks run in a test copy (main + the files) instead of the shared folder; `source`
    "held:<key>" builds it from the bytes held for review."""
    rows = con.execute("SELECT n, cmd FROM checks WHERE task=? AND approved=1 AND cmd != '' ORDER BY n", (tid,)).fetchall()
    paths = board_runtest.files_of(con, tid) if board_runtest.on(con) else []
    if not rows and not paths:
        return 0, 0, []
    run_id = None
    if gitmod.enabled():
        gitmod.ensure_main(con)  # no git: the board's main copy stands in for main
        run_id = gitmod.call("prepare-test", files=check_files(con, tid) if files is None else files,
                             source=source or "shared")["run"]
    try:
        bad, said = board_runtest.run(con, tid, me, paths, lambda cmd, limit: execute(cmd, limit, run_id),
                                      bool(run_id)) if paths else (0, [])
        if bad:
            return 1, 1, said  # it does not even run: its checks would only repeat that
        failed, total, lines = checks_in(con, tid, me, rows, timeout, run_id)
        return failed, total, said + lines
    finally:
        if run_id:
            gitmod.call("end-test", run=run_id)


def expectation(cmd):
    """COMMAND => EXPECTED -> (command, expected); expected is None for a plain command. An arrow inside quotes
    belongs to the command."""
    quote, i = "", 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif cmd.startswith(" => ", i):
            return cmd[:i].strip(), cmd[i + 4:].strip()
        i += 1
    return cmd, None


def argv(cmd):
    """The words of a check's command. One with a shell sign outside quotes (&& | ; > <) runs through sh: without a
    shell such a check could never pass (2026-12-19, bench run 11)."""
    bare = re.sub(r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", "", cmd)
    return ["sh", "-c", cmd] if re.search(r"[|&;<>]", bare) else shlex.split(cmd)


def judge(want, rc, out):
    """Did the product do what the example says? -> (rc, lines for the agent). !NAME expects an error with NAME."""
    if rc in (124, 126, 127):  # it never ran to an end
        return rc, []
    if want.startswith("!"):
        good, say = rc != 0 and want[1:].strip() in out, "an error with " + want[1:].strip()
    else:
        good, say = rc == 0 and out.strip() == want.replace("\\n", "\n"), want
    return (0, []) if good else (rc or 1, ["expected: " + say, "got: " + (board_flow.tail_excerpt(out) or "nothing")])


def execute(cmd, limit, run_id):
    """Runs one command (a list of words) where checks run: in a copy of test copy `run_id` as the sandbox user, or in
    the project folder. -> (rc, output)."""
    try:
        if run_id and gitmod.local():
            wd = gitmod.call("work", run=run_id)["dir"]
            try:
                p = subprocess.run(cmd, cwd=wd, capture_output=True, text=True, timeout=limit, env=dict(os.environ, CI="1"))
            finally:
                shutil.rmtree(wd, ignore_errors=True)
        elif os.environ.get("BOARD_RUNNER"):
            return sandbox_run(cmd, limit, run=run_id)
        else:
            p = subprocess.run(cmd, cwd=core.ROOT, capture_output=True, text=True, timeout=limit,
                               env=dict(os.environ, CI="1", PYTHONDONTWRITEBYTECODE="1"))
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timed out after %d s" % limit
    except FileNotFoundError:
        return 127, "command not found: %s" % cmd[0]
    except (OSError, ValueError) as e:
        return 126, str(e)


def checks_in(con, tid, me, rows, timeout, run_id):
    limit = timeout or float(os.environ.get("BOARD_CHECK_TIMEOUT", "120"))
    failed, lines = 0, []
    for r in rows:
        t0 = time.time()
        cmd, want = expectation(r["cmd"])
        try:
            words = argv(cmd)
        except ValueError as e:  # a quote that is never closed
            rc, out = 126, str(e)
        else:
            rc, out = execute(words, limit, run_id)
        secs = time.time() - t0
        told = []
        if want is not None:
            rc, told = judge(want, rc, out)
        file, line = board_flow.parse_location(out) if rc else (None, None)
        excerpt = ("; ".join(told) or board_flow.tail_excerpt(out)) if rc else ""
        with core.tx(con):
            con.execute("INSERT INTO check_runs(task,n,ts,rc,secs,excerpt,file,line,by_agent) VALUES(?,?,?,?,?,?,?,?,?)",
                        (tid, r["n"], t0 + secs, rc, secs, excerpt, file, line, me))
        if rc:
            failed += 1
            lines.append("check %d FAIL (exit %d, %.1fs)%s %s" % (
                r["n"], rc, secs, (" at %s%s" % (file, (":%d" % line) if line else "")) if file else "",
                cmd if told else excerpt))
            lines.extend("    | " + ln for ln in told or board_flow.failure_block(out))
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
            if not raw or tid in ids or (mod and board_review.resolve_module(con, raw) == mod):
                print("REVIEWING %s (already yours): %s" % (what, ", ".join(ids)))
                board_review.review_sheet(con, me, ids, mod)
                return
            raise core.Refuse("you are already reviewing %s (%s): finish it first with board pass %s or board fail %s "
                              "--reason \"...\"" % (what, ", ".join(ids), name, name))
        mod = None
        if tid and tid not in tasks:
            mod = board_review.resolve_module(con, raw)
            if not mod:
                core.need_task(tasks, raw)
        elif tid:
            mod = tasks[tid]["module"] if tasks[tid]["status"] == "review" else None
        else:
            waiting = core.waiting_reviews(tasks, me)
            mod = waiting[0]["module"] if waiting else None
        if mod:
            board_review.module_test(con, me, mod)
            return
        if tid and tid in tasks and tasks[tid]["status"] == "review":
            author = tasks[tid]["owner"]
            if family_blocks(author, me) and not getattr(a, "force", False):
                raise core.Refuse("%s was written by %s, your own family; another family has to test it" % (tid, author))
            board_fresh.refuse(con, tasks, me, [tid])
        orig(con, a, me)
        t = core.active_task(core.all_tasks(con), me)
        if t and t["status"] == "testing":
            warn_sibling(con, me, t["owner"], t["id"])
            board_review.review_sheet(con, me, [t["id"]], None)
    return run


def wrap_pass(orig):
    def run(con, a, me):
        tasks = core.all_tasks(con)
        ids, mod = board_review.targets(con, tasks, a.id, me)
        close = bool(getattr(a, "close", False)) or gitmod.enabled()  # with git on, the board pushes: always a close
        if mod is None and not close:  # one task, the original way (push instructions follow)
            t = tasks.get(ids[0])
            if t and t["status"] == "testing" and t["reviewer"] == me:
                attested = board_review.attest_for(getattr(a, "attest", ""), ids)[ids[0]]
                probs = board_review.pass_problems(con, t, attested, True)
                if probs:
                    raise core.Refuse(probs[0])
                board_runtest.prove(con, me, ids, None, getattr(a, "example", None))
            orig(con, a, me)
            return
        board_rounds.pass_many(con, a, me, ids, mod, close)
    return run


def wrap_fail(orig, modules=True):
    def run(con, a, me):
        tid = core.norm_id(a.id)
        t = core.all_tasks(con).get(tid)
        if modules and not t and board_review.resolve_module(con, a.id):
            return board_rounds.fail_module(con, a, me, board_review.resolve_module(con, a.id))
        testing = bool(t) and t["status"] == "testing" and t["reviewer"] == me
        if testing:
            gitmod.forget(con, t["module"] or tid)  # never push bytes that failed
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
        if testing and early.on(con):
            early.keep_failed(con, t)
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
        if testing:
            early.flag_waiting(con, tid)
    return run
