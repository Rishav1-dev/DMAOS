"""board_git - R7: the board commits and pushes exactly what passed.  MIT License (see LICENSE).

The policy side, run as boardsvc: which files belong to a module, the sensitive-path gate, the pushes table, the
owner's `board push ...` commands and the hooks the review flow calls. All file and git work happens in the root
service (setup/gitops.py over the git socket, BOARD_GIT); boardsvc never holds the token and never runs git in the
shared folder. Tests set BOARD_GIT_LOCAL=1 (and BOARD_GIT_CONF) to run gitops in this process instead.
"""
import argparse
import board_help
import json
import os
import re
import socket
import sys
import time

core = None  # board.py, set by board_v3.register
v3 = None    # board_v3


def migrate(con):
    con.execute("CREATE TABLE IF NOT EXISTS pushes(key TEXT PRIMARY KEY, mod TEXT, ids TEXT, state TEXT, "
                "reason TEXT, hash TEXT, approved INTEGER DEFAULT 0, ts REAL)")
    con.execute("CREATE TABLE IF NOT EXISTS submits(task TEXT PRIMARY KEY, files TEXT)")


def local():
    return os.environ.get("BOARD_GIT_LOCAL") == "1"


def enabled():
    return bool(os.environ.get("BOARD_GIT")) or local()


def call(op, **kw):
    req = dict(kw, op=op)
    if local():
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup"))
        import gitops
        try:
            res = dict(gitops.dispatch(gitops.load(os.environ["BOARD_GIT_CONF"]), req), ok=True)
        except (gitops.GitopsError, OSError, ValueError, KeyError) as e:  # what boardd's handler catches too
            res = {"ok": False, "error": str(e)}
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(600)
        try:
            s.connect(os.environ["BOARD_GIT"])
            s.sendall((json.dumps(req) + "\n").encode())
            s.shutdown(socket.SHUT_WR)
            buf = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
            res = json.loads(buf.decode("utf-8", "replace") or "{}")
        except (OSError, ValueError) as e:
            res = {"ok": False, "error": "the board's git service is not reachable (%s); the owner runs: "
                                         "board service restart --owner" % e}
        finally:
            s.close()
    if not res.get("ok"):
        raise core.Refuse(res.get("error") or "git %s failed" % op)
    return res


# ------------------------------------------------------------------ what a module is

def files_for(con, ids):
    tasks = core.all_tasks(con)
    paths = []
    for tid in ids:
        for f in core.jl(tasks[tid]["files"]) + core.jl(tasks[tid]["changed"]):
            if f not in paths:
                paths.append(f)
    return call("expand", files=paths)["files"]


def record_submit(con, tid, extra_paths=()):
    """At submit: the sha256 of every file the task declares, as the author leaves it (the bytes its stored diff
    shows). The reviewer's hold is compared with this, so bytes changed after the submit are never reviewed."""
    if not enabled():
        return
    t = core.all_tasks(con)[tid]
    paths = core.jl(t["files"]) + core.jl(t["changed"]) + [core.norm_path(p) for p in extra_paths if p]
    scratch = "sub-" + tid
    try:
        files = call("hold", key=scratch, files=call("expand", files=paths)["files"])["manifest"]["files"]
    finally:
        try:
            call("drop", key=scratch)
        except core.Refuse:
            pass
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO submits(task, files) VALUES(?,?)", (tid, json.dumps(files, sort_keys=True)))


def drift(con, hold_ids, held):
    """Paths whose held bytes differ from what the author submitted. None when a task has no record (submitted
    before the record existed): nothing can be compared then."""
    want = {}
    for tid in hold_ids:
        row = con.execute("SELECT files FROM submits WHERE task=?", (tid,)).fetchone()
        if not row:
            return None
        for path, h in json.loads(row["files"]).items():
            want.setdefault(path, set()).add(h)
    bad = {p for p in set(want) | set(held) if held.get(p) not in want.get(p, {"-none-"})}
    return sorted(bad)


def key_for(ids, mod):
    return mod or ids[0]


def module_title(con, mod):
    for r in con.execute("SELECT text FROM plans WHERE status='approved' ORDER BY id DESC"):
        m = re.search(r"^\s*module\s+%s\s*:\s*([^|\n]+)" % re.escape(mod), r["text"] or "", re.M)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return ""


def message_for(con, ids, mod):
    if mod:
        title = module_title(con, mod)
        return "Module %s%s (%s)" % (mod, (": " + title) if title else "", ", ".join(ids))
    t = core.all_tasks(con)[ids[0]]
    return "%s: %s" % (t["id"], t["title"])


def label(ids, mod):
    return "module %s" % mod if mod else ids[0]


# ------------------------------------------------------------------ pushing

# 2026-12-17 (prompt-injection gap 2): code an injected author could use against the people who run it. The reviewer
# is shown these lines; in product files they hold the push for the owner, like sensitive paths.
RISKY = [(re.compile(p), why) for p, why in (
    (r"\bsubprocess\b|\bos\.(system|popen|exec\w*|spawn\w*)\s*\(|\bchild_process\b", "runs commands"),
    (r"(?<![\w.])(eval|exec|compile|__import__)\s*\(", "runs dynamic code"),
    (r"\bsocket\b|\burllib\b|\bhttp\.client\b|\brequests\b|\bhttpx\b|\baiohttp\b|\bfetch\s*\(|\bXMLHttpRequest\b"
     r"|\bcurl\b|\bwget\b", "network"),
    (r"\bctypes\b|\bpickle\.loads?\b|\bmarshal\.loads?\b", "unsafe loading"),
)]
TEST_FILE = re.compile(r"(^|/)(tests?/|test_[^/]*$|[^/]*_test\.\w+$|[^/]*\.test\.\w+$)")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def risky_lines(rows, tests=True):
    """'path:line why: code' for every added line that matches RISKY, from stored diffs (rows with path, diff)."""
    out = []
    for r in rows:
        if not tests and TEST_FILE.search(r["path"]):
            continue
        n = 0
        for ln in (r["diff"] or "").splitlines():
            m = HUNK.match(ln)
            if m:
                n = int(m.group(1)) - 1
            elif ln.startswith(("+++", "---")):
                continue
            elif ln.startswith("+"):
                n += 1
                why = next((w for rx, w in RISKY if rx.search(ln[1:])), None)
                if why:
                    out.append("%s:%d %s: %s" % (r["path"], n, why, ln[1:].strip()[:80]))
            elif not ln.startswith("-"):
                n += 1
    return out


def risky_for(con, ids, tests=True):
    rows = [r for tid in ids for r in con.execute("SELECT path, diff FROM diffs WHERE task=? AND path != '' "
                                                  "ORDER BY path", (tid,))]
    return risky_lines(rows, tests)


def record(con, key, mod, ids, state, reason="", hash_="", approved=0):
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO pushes(key, mod, ids, state, reason, hash, approved, ts) "
                    "VALUES(?,?,?,?,?,?,?,?)", (key, mod or "", json.dumps(ids), state, reason, hash_, approved,
                                                time.time()))
        core.add_event(con, "board", "push_" + state, ids[0], key=key, reason=reason, hash=hash_)


def ensure_held(con, key, ids):
    man = call("held", key=key)["manifest"]
    if man is None:
        man = call("hold", key=key, files=files_for(con, ids))["manifest"]
    return man


def close_as(con, me, ids, result):
    """Finish the tasks (the reviewer, or the owner for a push he approved or retried)."""
    force = me == "owner"
    for tid in ids:
        v3.quiet(core.cmd_done, con, argparse.Namespace(id=tid, force=force, no_review=False, result=result,
                                                         changed=""), me)
    after = core.all_tasks(con)
    free = sorted({x["id"] for tid in ids for x in core.dependants(tid, after)
                   if x["status"] == "todo" and not core.unmet(x, after)})
    print("DONE %s.%s" % (", ".join(ids), ("  Now unblocked: " + ", ".join(free)) if free else ""))
    if me != "owner":
        v3.chain(con, me)


_READY = []


def pushes():
    """Git is set up, so a pass commits and pushes. False: the board merges into its own main copy instead."""
    if not enabled():
        return False
    if not _READY:
        _READY.append(bool(call("ready")["ready"]))
    return _READY[0]


_MAIN = []


def ensure_main(con):
    """Without git: make the board's main copy once, from the shared folder minus every file of work not done yet."""
    if _MAIN or not enabled() or pushes():
        return
    out = set()
    for t in core.all_tasks(con).values():
        if t["status"] != "done":
            out.update(core.jl(t["files"]) + core.jl(t["changed"]))
    call("main-init", exclude=sorted(out))
    _MAIN.append(True)


def notice(argv_cmd):
    """The line every board command starts with while git is not set up (not the MCP server's own calls)."""
    if argv_cmd in ("prompt", "review-status", "git"):
        return None
    if os.environ.get("BOARD_HARDENED") != "1" and os.environ.get("BOARD_GIT_NOTICE") != "1":
        return None
    try:
        if pushes():
            return None
    except core.Refuse:
        return None
    return "Git is not set up: " + board_help.on_pc("board git setup --owner") + " (until then the board merges reviewed work into its own main copy; nothing reaches GitHub)"


def merge_local(con, me, ids, mod, close=None):
    """Without git: the held bytes go into the board's main copy; then the tasks are finished."""
    key = key_for(ids, mod)
    ensure_held(con, key, ids)
    res = call("merge-local", key=key)
    call("drop", key=key)  # before the tasks finish: the module's next review must never pick up this round's copy
    (close or (lambda r: close_as(con, me, ids, r)))("merged into the board's main copy (%s)" % res["hash"])
    print("MERGED %s into the board's main copy (git is not set up: nothing is pushed)." % label(ids, mod))
    risky = risky_for(con, ids, tests=False)
    record(con, key, mod, ids, "merged", reason=("risky code for the owner to read: " + "; ".join(risky[:10]))
           if risky else "", hash_=res.get("hash", ""))
    return True


def ship(con, me, ids, mod, approved=False, close=None):
    """Gate, commit and push the held bytes; finish the tasks only after the push. -> True when finished."""
    if not pushes():
        return merge_local(con, me, ids, mod, close)
    key = key_for(ids, mod)
    man = ensure_held(con, key, ids)
    files = sorted(man["files"])
    if not approved:
        hits = call("hits", files=files)["files"]
        if hits:
            record(con, key, mod, ids, "gated", "touches %s" % ", ".join(hits))
            print("PUSH WAITS FOR THE OWNER: %s touches sensitive files: %s." % (label(ids, mod), ", ".join(hits)))
            print("  Owner: board push approve %s --owner   or   board push reject %s --owner --reason \"...\""
                  % (key, key))
            return False
        risky = risky_for(con, ids, tests=False)
        if risky:
            record(con, key, mod, ids, "gated", "risky code: " + "; ".join(risky[:10]))
            print("PUSH WAITS FOR THE OWNER: %s adds risky code (the owner reads it first):" % label(ids, mod))
            for ln in risky[:10]:
                print("  " + ln)
            print("  Owner: board push approve %s --owner   or   board push reject %s --owner --reason \"...\""
                  % (key, key))
            return False
    try:
        res = call("commit-push", key=key, message=message_for(con, ids, mod))
    except core.Refuse as e:  # the tasks are passed already: never lose the push, hold it for the owner
        res = {"state": "held", "reason": "the board's git work failed: %s" % e}
    if res.get("state") == "held":
        record(con, key, mod, ids, "held", res.get("reason", ""), approved=1 if approved else 0)
        print("PUSH WAITS FOR THE OWNER: %s is not pushed: %s" % (label(ids, mod), res.get("reason", "")))
        print("  Owner: board push retry %s --owner   or   board push reject %s --owner --reason \"...\""
              % (key, key))
        return False
    pushed = res.get("state") == "pushed"
    result = "pushed %s" % res["hash"] if pushed else "nothing to push"
    call("drop", key=key)  # before the tasks finish: the module's next review must never pick up this round's copy
    (close or (lambda r: close_as(con, me, ids, r)))(result)
    if pushed:
        print("PUSHED %s: %s \"%s\"" % (label(ids, mod), res["hash"], message_for(con, ids, mod)))
        sync = call("sync", commit=res["commit"])["result"]
        if not sync.startswith("synced"):
            print("  Note: %s" % sync)
    else:
        print("Nothing to push for %s: its files already equal main." % label(ids, mod))
    record(con, key, mod, ids, "pushed" if pushed else "empty", hash_=res.get("hash", ""))
    return True


def forget(con, key):
    """A module goes back for work: its held bytes and waiting push are dropped (never pushed stale)."""
    if not enabled() or not key:
        return
    try:
        call("drop", key=key)
    except core.Refuse:
        pass
    with core.tx(con):
        con.execute("DELETE FROM pushes WHERE key=? AND state IN ('gated','held')", (key,))


def waiting(con):
    return con.execute("SELECT * FROM pushes WHERE state IN ('gated','held') ORDER BY ts").fetchall()


def cmd_push(con, a, me):
    if a.action == "list":
        rows = waiting(con)
        if not rows:
            print("Nothing waits to be pushed.")
        for r in rows:
            print("%s %s (%s): %s" % (r["key"], r["state"].upper(), ", ".join(json.loads(r["ids"])), r["reason"]))
        return
    v3.require_owner(me, "board push %s" % a.action)
    key = (a.key or "").strip()
    row = con.execute("SELECT * FROM pushes WHERE key=? AND state IN ('gated','held')", (key,)).fetchone()
    if not row:
        raise core.Refuse("nothing waits to be pushed for %s (board push list)" % (key or "?"))
    ids, mod = json.loads(row["ids"]), row["mod"] or None
    if a.action == "approve":
        if row["state"] != "gated":
            raise core.Refuse("%s is held, not waiting for approval: board push retry %s --owner" % (key, key))
        ship(con, me, ids, mod, approved=True)
    elif a.action == "retry":
        ship(con, me, ids, mod, approved=bool(row["approved"]) or row["state"] == "held")
    else:
        reason = (a.reason or "").strip()
        if not reason:
            raise core.Refuse('say why: board push reject %s --owner --reason "..."' % key)
        tasks = core.all_tasks(con)
        authors = sorted({tasks[t]["owner"] or "" for t in ids} - {""})
        with core.tx(con):
            for tid in ids:
                t = tasks[tid]
                note = (t["note"] + "\n" if t["note"] else "") + "[push rejected by the owner at %s] %s" % (
                    core.clock(time.time()), reason)
                con.execute("UPDATE tasks SET status='todo', owner=NULL, claimed_at=NULL, reviewer=NULL, note=?, "
                            "stage_at=? WHERE id=?", (note, time.time(), tid))
                core.add_event(con, me, "fail", tid, reason=reason, was=t["owner"])
        forget(con, key)
        print("REJECTED the push of %s: %s are back to %s with your reason." % (
            label(ids, mod), ", ".join(ids), ", ".join(authors) or "the queue"))


def banner(con):
    """First lines of board status for the owner."""
    if os.environ.get("BOARD_HARDENED") == "1" and not enabled():
        return ["Git is not set up: " + board_help.on_pc("board git setup --owner")]
    return []


def footer(con):
    if not enabled():
        return []
    out = []
    for r in waiting(con):
        cmd = ("board push approve %s --owner" % r["key"]) if r["state"] == "gated" else \
              ("board push retry %s --owner" % r["key"])
        out += ["Push waits (%s): %s" % (r["key"], r["reason"]),
                "  %s   or   board push reject %s --owner --reason \"...\"" % (cmd, r["key"])]
    if not pushes():  # no git: nothing is pushed, so nothing is "not pushed"
        return out
    try:
        loose = call("outside")["files"]
    except core.Refuse:
        loose = []
    declared = set()
    for t in core.all_tasks(con).values():
        declared.update(core.jl(t["files"]) + core.jl(t["changed"]))
    loose = [f for f in loose if f not in declared and not any(f.startswith(d.rstrip("/") + "/") for d in declared)]
    if loose:
        shown = ", ".join(loose[:8]) + (" (+%d more)" % (len(loose) - 8) if len(loose) > 8 else "")
        out += ["Not pushed (changed outside any task): %s" % shown,
                "  To push one: board add \"...\" --files %s --owner" % loose[0]]
    return out


def register(sub, cmd):
    def event_core(ev, tasks):
        if not ev["kind"].startswith("push_"):
            return None
        d = json.loads(ev["detail"] or "{}")
        state = ev["kind"][5:]
        if state == "pushed":
            return "the board pushed %s (%s)" % (d.get("key"), d.get("hash"))
        if state == "merged":
            return "the board merged %s into its main copy (%s); git is not set up, so nothing was pushed%s" % (
                d.get("key"), d.get("hash"), ("; " + d["reason"]) if d.get("reason") else "")
        if state == "empty":
            return "%s had nothing to push (its files equal main)" % d.get("key")
        return "the push of %s waits for the owner: %s" % (d.get("key"), d.get("reason"))
    core.add_hook("event_text", event_core)
    sp = cmd("push", cmd_push, "pushes waiting for the owner: list, approve, reject, retry")
    sp.add_argument("action", choices=["list", "approve", "reject", "retry"])
    sp.add_argument("key", nargs="?", default="")
    sp.add_argument("--reason", default="")
