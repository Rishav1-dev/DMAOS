"""board_v3 - the wiring of the board's newer features: it hands the running board to the parts below, adds their
hooks and registers their commands. MIT License (see LICENSE).

The parts (the step numbers match docs/HISTORY.md):
  board_who.py     who is acting: who() / require_owner(), owner-only flags, sibling and solo agents (step 2)
  board_backup.py  the signed state backup (step 2)
  board_status.py  compact output: one table of rewrite rules, BOARD_VERBOSE=1 switches it off (step 4)
  board_flow.py    offers and the next step, claims, modules, settings, task briefs (steps 3 and 5)
  board_checks.py  acceptance checks, `board verify`, disputes, failure routing (step 6)
  board_review.py  what a reviewer reads: the review sheet, who may review a module, the module test (step 5)
  board_rounds.py  submit and done, the reviewer's own copy, passing or failing a module, `board wait`
  board_map.py     the code map: each file's names and inputs, its imports and its task (`board map`, briefs)
  board_audit.py   the optional audit phase after the last module: the owner's yes or no, findings, proven fixes
"""
import argparse
import board_git as gitmod
import board_switch as switch
import board_plan as plan
import board_project as project
import board_help as helpmod
import json
import os
import re
import sys
import board_who
import board_audit
import board_backup
import board_status
import board_flow
import board_again
import board_fresh
import board_map
import board_checks
import board_early
import board_review
import board_rounds
import board_runtest
from board_who import CMD, COMPACT, NO_PINGS, WAITING, guard_owner_flags
# Names other files reach as v3.X (board_extra, board_plan, board_project, board_git), so they need not know
# which part holds them.
from board_who import agent_module, alive, migrate, others_here, quiet, require_owner, setting, who  # noqa: F401
from board_backup import load_state  # noqa: F401
from board_status import install_filter  # noqa: F401
from board_flow import chain, extract  # noqa: F401
from board_checks import run_checks  # noqa: F401
from board_review import WAIT_SECONDS, resolve_module  # noqa: F401

core = None      # the running board module (board.py)
extra = None     # board_extra
identity = None  # board_identity

PARTS = (board_who, board_backup, board_status, board_flow, board_checks, board_review, board_rounds, board_early, board_runtest, board_fresh, board_again,
         board_map, board_audit)


def connect(core_module, extra_module, identity_module):
    """Called once by board_extra when it loads this file: every part gets the running board, board_extra and
    board_identity."""
    global core, extra, identity
    core, extra, identity = core_module, extra_module, identity_module
    for part in PARTS:
        part.core, part.extra, part.identity = core, extra, identity


def patch_pings():
    def no_pings(con, me):
        return CMD[0] in NO_PINGS  # not marked seen either

    def collect_pings(evs, con, me):
        if board_fresh.label_only(con, me):
            return []  # a subagent here for one review sees nothing else
        evs = [e for e in evs if me == "owner" or e["kind"] != "agent_joined"]  # joins: the owner's news only
        evs = sorted(evs, key=lambda e: 0 if e["kind"] == "fail" else 1)  # failures first
        return group_news(evs, core.all_tasks(con))
    core.add_hook("skip_pings", no_pings)
    core.add_hook("pings", collect_pings)

    def ping_text(s, ev, tasks, me):
        """A grouped event reads as one line for the module: 'A2 is TESTING module M1: T1, T3'."""
        d = json.loads(ev["detail"] or "{}")
        ids, mod = d.get("group"), d.get("module")
        if not ids:
            return s
        t = tasks.get(ev["task"])
        one = '%s "%s"' % (ev["task"], t["title"]) if t else ev["task"]
        s = s.replace(one, "module %s: %s" % (mod, ", ".join(ids)), 1)
        return re.sub(r"\b(board (?:test|claim) )%s\b" % re.escape(ev["task"]), r"\g<1>" + mod, s)
    core.add_hook("ping_line", ping_text)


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
        return None
    core.add_hook("event_text", event_core)


def patch_state():
    def dump_state(d):
        d.pop("sig", None)
        d["sig"] = board_backup._sign(d)
        return d
    core.add_hook("saved_state", dump_state)


def register(sub, cmd):
    if COMPACT:
        core.set_hook("render_status", board_status.render_status_compact)
    core.AGENT_CMDS.update({"verify", "edit", "wait", "review-shell", "review-status"})
    plan.core, plan.v3 = core, sys.modules[__name__]
    plan.register(sub, cmd)
    project.core, project.v3 = core, sys.modules[__name__]
    project.register(sub, cmd)
    gitmod.core, gitmod.v3 = core, sys.modules[__name__]
    gitmod.register(sub, cmd)
    board_review.patch_flow()
    board_early.register()
    board_fresh.register()
    board_again.register()
    board_audit.register(sub)
    core.set_hook("chain", board_flow.chain)
    core.set_hook("parked", board_rounds.parked)
    board_flow.patch_after_claim()
    patch_pings()
    patch_events()
    patch_state()
    # after every command: a pass or fail also ends the review copy
    core.add_hook("before_export", board_rounds.end_stale_reviews)
    core.add_hook("after_export", board_backup.export_backup)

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
    cmd("brief", board_flow.cmd_brief, "the task on one screen: goal, files, needs, checks, last failure, context").add_argument("id", nargs="?", default="")
    cmd("map", board_map.cmd_map, "the code map: tasks, their files, what each file has and who uses it").add_argument("what", nargs="?", default="")
    sp = cmd("edit", board_flow.cmd_edit, "change the brief, context or module of a task nobody started")
    sp.add_argument("id")
    for opt in ("--brief", "--ctx", "--module"):
        sp.add_argument(opt, default=None)
    sp = cmd("module", board_flow.cmd_module, "modules: add, assign, unassign, remove, list")
    sp.add_argument("action", choices=["add", "assign", "unassign", "remove", "list"])
    sp.add_argument("first", nargs="?", default="")
    sp.add_argument("second", nargs="?", default="")
    sp.add_argument("--paths", default="")
    sp = cmd("setting", board_flow.cmd_setting, "board settings (cross_module on|off)")
    sp.add_argument("key")
    sp.add_argument("value", nargs="?", default="")
    sp = cmd("check", board_checks.cmd_check, "acceptance checks of a task: add, approve, remove, list; dispute "
                                              "(the agent says a check is wrong), keep (the owner keeps a disputed check)")
    sp.add_argument("action", choices=["add", "approve", "remove", "list", "dispute", "keep"])
    sp.add_argument("task")
    sp.add_argument("rest", nargs="*")
    sp.add_argument("--cmd", dest="check_cmd", default="", help="command to run (only runs once the owner approves it)")
    sp = cmd("wait", board_rounds.cmd_wait, "wait (without polling) until there is work or a review for you")
    sp.add_argument("--timeout", type=float, default=0, help="seconds (default %d)" % board_review.WAIT_SECONDS)
    sp = cmd("verify", board_checks.cmd_verify, "run the approved automatic checks of the task you are testing")
    sp.add_argument("id")
    sp.add_argument("--timeout", type=float, default=0)
    sp = cmd("review-shell", board_rounds.cmd_review_shell, "during a review: run a shell command in your copy of the code under review")
    sp.add_argument("command")
    sp.add_argument("--timeout", type=float, default=0)
    cmd("review-status", board_rounds.cmd_review_status,
        "whether you are reviewing now (your shell then runs in the review copy)")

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
    opt("pass", "--example", action="append", default=[], help="CODE => RESULT: the board runs it on the reviewed work")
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
    for name, w in (("status", board_flow.wrap_status), ("claim", board_flow.wrap_claim), ("add", board_flow.wrap_add),
                    ("test", board_checks.wrap_test), ("pass", board_checks.wrap_pass), ("fail", board_checks.wrap_fail),
                    ("submit", board_rounds.wrap_submit), ("done", board_rounds.wrap_done)):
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
        board_fresh.SAID[0] = False
        orig(con, a, me)
        if wait and board_fresh.SAID[0]:
            print("Then run board wait.")
        elif wait:
            board_rounds.cmd_wait(con, argparse.Namespace(timeout=0, chained=True), me)
    return run
