"""board_audit - the optional audit phase, after the last module.  MIT License (see LICENSE).

When everything is in main the board asks the owner once: audit or not. Nothing happens without a yes (it costs time and
money). With a yes the board writes a clean copy of main into a folder. The auditors, in a container of their own without a
network (compose.yaml, profile audit), read that copy and cannot change it. Each sends one report. The board trusts none:
it looks up the quoted lines itself, and it says which files nobody has reviewed. An auditor's example (run, now, should be)
is run by the board in its sandbox, on the version that was read: when "now" does not come out, the finding is refused.
What has no example is marked "seen in the code".

The owner decides on every finding. Accepted ones become an owner request: an agent plans the fix, the owner approves the
plan, and it is built and reviewed like all work. When everything is in main again the board runs the examples on the new
version: a finding is fixed only when "should be" comes out."""
import argparse
import json
import os
import re
import sqlite3
import time

import board_audit_code as code
import board_git as gitmod
import board_project as project
from board_who import require_owner, setting

core = None  # set by board_v3.connect
extra = None

IN = os.environ.get("BOARD_AUDIT_IN", "/var/lib/dmaos-audit")        # the copies of main
OUT = os.environ.get("BOARD_AUDIT_OUT", "/var/lib/dmaos-audit-out")  # the auditors' reports
MOST = 4 * 1024 * 1024
ASK = "ALL MODULES COMPLETED. PROCEED WITH OPTIONAL AUDIT PHASE?"
UP = "docker compose --profile audit up -d --build"
SEVERITIES = ("critical", "high", "medium", "low")
OPEN = ("waits for you", "STILL THERE")
HIDDEN = ("refused", "same")  # an example that came out differently; the same thing told twice
EACH = 30  # seconds for one example
TRIES = 3  # for an example that cannot be run, although the sandbox works


# ------------------------------------------------------------------ what is known

def state(con):
    try:
        x = json.loads(setting(con, "audit", "") or "{}")
    except ValueError:
        x = {}
    return x if isinstance(x, dict) else {}


def save(con, x):
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('audit', ?)", (json.dumps(x),))


def clean(v, most=200):
    """Text from the audit, on one line and without control characters: it was written by others."""
    return " ".join("".join(c if c.isprintable() else " " for c in str("" if v is None else v)).split())[:most]


def number(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def dicts(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def reports():
    """What the auditors wrote -> [(version, auditor, report)]. Another container wrote it: who wrote a file says the kernel,
    and every field is checked here."""
    out = []
    try:
        names = sorted(os.listdir(OUT))[:200]
    except OSError:
        return out
    for n in names:
        m = re.fullmatch(r"(\d{1,9})-auditor([1-9])\.json", n)
        if not m:
            continue
        try:
            fd = os.open(os.path.join(OUT, n), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(fd, "rb") as f:
                x = json.loads(f.read(MOST)) if os.fstat(f.fileno()).st_uid == 3000 + int(m[2]) else None
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(x, dict):
            out.append((int(m[1]), "auditor" + m[2], x))
    return out


def changed():
    """A mark that is another one after an auditor wrote something."""
    try:
        return tuple(sorted((e.name, e.stat(follow_symlinks=False).st_mtime_ns) for e in os.scandir(OUT)))[:200]
    except OSError:
        return None


def version(n):
    """The files of one copy of main -> {path: text}, or None: it is not kept any more."""
    top = os.path.join(IN, str(n))
    return code.files(top)[0] if n and os.path.isdir(top) else None


def sync(con):
    """The state with everything the auditors have reported by now."""
    st = state(con)
    if st.get("choice") != "started":
        return st
    mark = json.dumps([st.get("n"), changed()])
    if st.get("synced") == mark:
        return st
    try:
        with core.tx(con):  # two readers at once: the second one finds it done
            st = state(con)
            if st.get("choice") == "started" and st.get("synced") != mark:
                st = dict(take(st), synced=mark)
                save(con, st)
    except sqlite3.OperationalError:  # read-only or busy: the next one writes it down
        pass
    return st


def take(st):
    now, copies = version(st.get("n")) or {}, {}
    found, at_work, reviewed = list(st.get("findings") or []), {}, dict(st.get("reviewed") or {})
    keys = {k for f in found for k in f["keys"]}
    for n, who, x in reports():
        if n < st.get("first", 0) or n > st.get("n", 0):
            continue  # another project's, or an audit from before
        if n not in copies:
            copies[n] = version(n)
        files = copies[n]
        if files is None:
            continue
        sent = number(x.get("reports")) > 0
        read, told = [[p for p in (x.get(k) if isinstance(x.get(k), list) else [])[:5000] if isinstance(p, str) and p in files]
                      for k in ("read", "reported")]
        if sent and n >= st.get("since", 0):  # what was read after the last report is in no report
            reviewed.update({p: code.mark(files[p]) for p in told})
        if n == st.get("n"):
            at_work[who] = {"read": len(read), "sent": sent}
        for i, f in enumerate(dicts(x.get("findings"))[:500]):
            key, path = "%d-%s-%d" % (n, who, i), f.get("file")
            if key in keys or f.get("severity") not in SEVERITIES or not isinstance(path, str) or path not in files:
                continue
            quote = str(f.get("code") or "")[:1500]
            line = code.find(files[path], quote, number(f.get("line")))
            if not line:
                continue
            keys.add(key)
            ex = {k: str(f.get(k) or "").strip()[:2000 if k == "run" else 500] for k in ("run", "now", "should_be")}
            if not all(ex.values()):
                ex = {}
            new = {"id": len(found) + 1, "keys": [key], "n": n, "who": [who], "severity": f["severity"], "file": path, "line": line,
                          "code": quote, "title": clean(f.get("title"), 140), "problem": clean(f.get("problem"), 1500), "fix": clean(f.get("fix"), 1500), **ex}
            same = twin(found, new)
            if same:
                join(same, new)
            else:
                found.append(new)
    for f in found:
        f["here"] = code.find(now.get(f["file"], ""), f["code"], f["line"])  # 0: these lines are gone
    return dict(st, findings=found, auditors=at_work, reviewed=reviewed, files=len(now),
                unread=[p for p, t in now.items() if reviewed.get(p) != code.mark(t)][:500])


def twin(found, f):
    """A finding of another auditor about the same place, not decided yet: most likely the same thing. One auditor's two
    issues stay two. An example speaks for its own issue only: both have the same one, or one is proven and the other has none."""
    for o in found:
        if o is f or o.get("mark") or o.get("fixed") or set(o["who"]) & set(f["who"]) or (o["n"], o["file"], o["line"]) != (f["n"], f["file"], f["line"]):
            continue
        bare, other = (o, f) if f.get("run") else (f, o)
        if all(o.get(k) == f.get(k) for k in ("run", "now", "should_be")) or not bare.get("run") and other.get("proof") == "proven":
            return o


def join(old, new):
    """One finding out of two. It may be something else after all, so what the other auditor wrote stays in it."""
    known = [[old["title"], old["problem"]]] + old.get("also", [])
    old["also"] = known[1:] + [x for x in [[new["title"], new["problem"]]] + new.get("also", []) if x not in known]
    old["keys"] += new["keys"]
    old["who"] = sorted(set(old["who"]) | set(new["who"]))
    old["severity"] = min(old["severity"], new["severity"], key=SEVERITIES.index)


# ------------------------------------------------------------------ the examples

def due(st):
    """Findings whose example has to run: a new one on the version its auditor read, a proven one on every later version."""
    return [f for f in st.get("findings") or [] if f.get("run") and f.get("mark") not in HIDDEN + ("dismissed",)
            and f.get("proof") != "seen" and f.get("ran") != (st["n"] if f.get("proof") else f["n"])]


def check(con, limit=20.0):
    """Runs the examples that are due, for about this long -> False: the sandbox did not answer. One that cannot be run
    goes behind the others."""
    end, copies = time.monotonic() + limit, {}
    try:
        while time.monotonic() < end:
            st = sync(con)
            todo = due(st) if st.get("choice") == "started" else []
            if not todo:
                return True
            f = min(todo, key=lambda f: f.get("tries", 0))
            n = st["n"] if f.get("proof") else f["n"]
            try:
                if n not in copies:
                    copies[n] = gitmod.call("prepare-test", files=[], source="audit:%d" % n)["run"]
            except core.Refuse:
                if version(n) is not None:
                    return False
                rc, out = None, "this version is not kept any more"
            else:
                rc, out = try_it(f["run"], copies[n])
                if rc == 126:  # it was not run. The machine or this example? A program that always works tells
                    if try_it("python3 -c pass", copies[n])[0] != 0:
                        return False
                    if tried(con, f["id"]) < TRIES:
                        continue
            settle(con, f["id"], n, rc, out)
        return True
    finally:
        for run in copies.values():
            try:
                gitmod.call("end-test", run=run)
            except core.Refuse:
                pass


def try_it(cmd, run):
    import board_checks
    import board_runtest
    try:
        words = board_runtest.example_argv(cmd)
    except ValueError as e:  # a quote that is never closed
        return 1, str(e)
    return board_checks.execute(words, EACH, run)


def tried(con, fid):
    """One more try that did not run -> how many there were."""
    with core.tx(con):
        st = state(con)
        f = next((x for x in st.get("findings") or [] if x["id"] == fid), {})
        f["tries"] = f.get("tries", 0) + 1
        save(con, st)
    return f["tries"]


def settle(con, fid, n, rc, out):
    """Writes down what came out of one example, and tells the auditor."""
    import board_checks
    fits = lambda want: rc is not None and board_checks.judge(want, rc, out)[0] == 0  # noqa: E731
    with core.tx(con):
        st = state(con)
        f = next((x for x in st.get("findings") or [] if x["id"] == fid), None)
        if f is None or f not in due(st):
            return  # another process was faster
        f.pop("tries", None)
        f["ran"], f["got"] = n, "".join(c if c.isprintable() or c == "\n" else " " for c in out[-600:]).strip()
        if f.get("proof"):
            f["fixed"] = fits(f["should_be"])
        elif rc in (None, 126):  # it could not be run
            f["proof"] = "seen"
        elif fits(f["now"]) and not fits(f["should_be"]):
            f["proof"] = "proven"
            same = twin(st["findings"], f)
            if same:  # seen by one, proven by another: one finding, told by the one who proved it
                for k in ("title", "problem", "fix"):
                    same[k], f[k] = f[k], same[k]
                join(same, f)
                same.update({k: f[k] for k in ("run", "now", "should_be", "proof", "ran", "got")})
                f["mark"] = "same"
        else:
            f["mark"] = "refused"
            f["told"] = ("refused: it already prints what you say it should" if fits(f["should_be"]) else
                         "refused: its example did not end after %d seconds" % EACH if rc == 124 else
                         "refused: its example came out differently. now, you said: %s\nthe board got (exit %s): %s" % (f["now"], rc, f["got"] or "nothing"))
        save(con, st)
    told = {k: x.get("told") or ("proven" if x.get("proof") == "proven" else "not proven: " + x.get("got", "")) for x in st["findings"]
            if x.get("run") and (x.get("proof") or x.get("told")) for k in x["keys"]}
    try:
        gitmod.call("answer-audit", answers=told)
    except core.Refuse:
        pass  # the auditor hears nothing, the owner sees it all the same


def checker():
    """In the board's background process: an example runs as soon as its report is there."""
    con, wait = None, 1
    while True:
        time.sleep(wait)
        try:
            con = con or core.connect()
            wait = 1 if check(con) else 15
        except Exception:
            con, wait = None, 15


def name():
    return os.environ.get("BOARD_PROJECT_NAME") or "main"


def word(con, f):
    """Where a finding stands, for the owner."""
    if f.get("mark") == "dismissed":
        return "dismissed"
    by = " (R%s)" % f["request"] if f.get("request") else ""
    if f.get("run") and not f.get("proof"):
        return "being checked"
    if f.get("proof") == "proven" and f.get("fixed"):
        return "FIXED, proven" + by
    if f.get("proof") != "proven" and not f.get("here"):
        return "changed" + by
    if f.get("mark") == "accepted":
        row = con.execute("SELECT status FROM plan_requests WHERE id=?", (f.get("request"),)).fetchone()
        return "being fixed (R%s)" % f["request"] if row and row[0] != "done" or finished(con) is False else "STILL THERE"
    return "waits for you"


def ranked(st):
    return sorted([f for f in st.get("findings") or [] if f.get("mark") not in HIDDEN], key=lambda f: (SEVERITIES.index(f["severity"]), f["id"]))


def finished(con):
    """Is every module in main, with nothing planned or asked for?"""
    n, left = con.execute("SELECT COUNT(*), COALESCE(SUM(status != 'done'), 0) FROM tasks").fetchone()
    return n > 0 and not left and project.phase(con) == "work" and not project.owner_pending(con)


# ------------------------------------------------------------------ after the last module

def after_done(con, me):
    """Runs after every finished task. The last one: ask the owner, or give a running audit the new version."""
    if not finished(con):
        return
    st = state(con)
    if st.get("choice") == "skipped":
        return
    again = st.get("choice") == "started"
    with core.tx(con):  # two agents may finish at the same moment: one of them says it
        last = dict(con.execute("SELECT kind, MAX(id) FROM events WHERE kind IN ('done','all_done','audit_again') GROUP BY kind").fetchall())
        if max(last.get("all_done") or 0, last.get("audit_again") or 0) > (last.get("done") or 0):
            return
        core.add_event(con, me, "audit_again" if again else "all_done", "")
    if again:
        try:
            export(con, st)
        except core.Refuse as e:  # the work is in main all the same: the owner sees it and starts the audit again
            print("Note for the owner: the audit did not get the new version: %s" % e)


def export(con, st, again=False):
    seen = st.get("reviewed") or {}
    got = gitmod.call("export-audit", about={"project": name(), "note": st.get("note") or "", "reviewed": seen if len(seen) <= 2000 else {}})
    st = dict(st, choice="started", n=got["n"], first=st.get("first") or got["n"], commit=got["commit"], at=time.time())
    if again:  # every file once more: the reports up to now do not count for that
        st["since"] = got["n"]
    with core.tx(con):
        save(con, st)
    return sync(con)


def footer(con):
    """The lines under "waiting for you" in the owner's status."""
    st = sync(con)
    if not st.get("choice"):
        return [ASK, "  Yes: board audit start --owner      (it costs time and money: AI auditors read the whole code)",
                "  No:  board audit skip --owner"] if finished(con) else []
    new = [f for f in ranked(st) if word(con, f) in OPEN] if st["choice"] == "started" else []
    return ["%d audit finding%s: board audit --owner" % (len(new), " waits for you" if len(new) == 1 else "s wait for you")] if new else []


def view(con):
    """What the dashboard shows of it; None: nothing to say."""
    st = sync(con)
    if not st.get("choice"):
        return {"ask": ASK, "yes": "board audit start --owner", "no": "board audit skip --owner"} if finished(con) else None
    if st["choice"] != "started":
        return None
    return {"n": st.get("n"), "up": UP, "files": st.get("files", 0), "unread": len(st.get("unread") or []),
            "auditors": len(st.get("auditors") or {}), "sent": sum(a["sent"] for a in (st.get("auditors") or {}).values()),
            "findings": [{"id": f["id"], "title": f["title"], "severity": f["severity"], "at": "%s:%d" % (f["file"], f["here"] or f["line"]),
                          "proven": f.get("proof") == "proven", "state": word(con, f)} for f in ranked(st)]}


# ------------------------------------------------------------------ the owner's commands

def start(con, a):
    st = sync(con)  # with the last reports: what they cover is not given out again
    st = export(con, dict(st, note=(a.note or st.get("note") or "").strip()[:1000], reviewed={} if a.all else st.get("reviewed") or {}), a.all)
    with core.tx(con):
        core.add_event(con, "owner", "audit_started", "", n=st["n"])
    left = con.execute("SELECT COUNT(*) FROM tasks WHERE status != 'done'").fetchone()[0]
    print("AUDIT, version %d: a clean copy of main%s is ready, %d file(s) to review." % (
        st["n"], " (%s)" % st["commit"] if st["commit"] else "", len(st.get("unread") or [])))
    if left:
        print("  %d task(s) are not finished: the audit reads main as it is now." % left)
    print("On your PC, in the DMAOS folder:\n  1. %s\n"
          "  2. cd audit/agent, start Claude Code there and say: start 3 auditors\n"
          "They can only read the code: no internet, nothing to change. What they find: board audit --owner" % UP)


def skip(con):
    st = state(con)
    if st.get("choice") == "started":
        print("The audit is over for the board. Its container: docker compose --profile audit stop auditors")
    with core.tx(con):
        save(con, dict(st, choice="skipped"))
        core.add_event(con, "owner", "audit_skipped", "")
    print("NO AUDIT. The board does not ask again; you can start one at any time: board audit start --owner")


def pick(con, words):
    """F1 F2 or 1,2 or high -> findings"""
    check(con)
    st, out = sync(con), []
    by = {f["id"]: f for f in ranked(st)}
    if st.get("choice") != "started" or not by:
        raise core.Refuse("there are no findings of an audit yet: board audit --owner")
    for w in " ".join(words).replace(",", " ").split():
        if w.lower() in SEVERITIES:
            out += [f for f in by.values() if f["severity"] == w.lower() and word(con, f) in OPEN]
            continue
        n = w.lstrip("Ff")
        if not n.isdigit() or int(n) not in by:
            raise core.Refuse("there is no finding %s: board audit --owner lists them" % clean(w, 20))
        out.append(by[int(n)])
    if not out:
        raise core.Refuse("say which findings, for example F1 F3, or all of one grade: high")
    return list({f["id"]: f for f in out}.values())


def show(con, a):
    for f in pick(con, a.what):
        print("F%d %s: %s   [%s]\n  %s:%d, found by %s" % (f["id"], f["severity"].upper(), f["title"], word(con, f), f["file"],
                                                          f["here"] or f["line"], " and ".join(f["who"])))
        print("\n".join("    | " + "".join(c if c.isprintable() or c == "\t" else " " for c in x)[:200] for x in f["code"].splitlines()))
        print("  Problem: %s" % f["problem"])
        for title, problem in f.get("also") or []:
            print("  also: %s: %s" % (title, problem))
        if f.get("proof") == "proven":
            print("  PROVEN, run by the board:\n    run:       %s\n    it printed: %s\n    should be: %s" % (
                f["run"].replace("\n", "\n               "), f["now"], f["should_be"]))
            if f.get("ran") != f["n"]:
                print("    version %d: %s" % (f["ran"], f["got"] or "nothing"))
        elif not f.get("run") or f.get("proof"):
            print("  Seen in the code, not proven: the board only checked that these lines are there.")
            if f.get("run"):
                print("  Its example could not be run: %s\n    run: %s" % (clean(f["got"], 600) or "no reason given", clean(f["run"], 600)))
        if f["fix"]:
            print("  Fix: %s" % f["fix"])
        for t in core.sorted_tasks(core.all_tasks(con)):
            if f["file"] in core.jl(t["files"]) and "spec" in t.keys() and t["spec"]:
                print("  What you asked for there (%s): %s" % (t["id"], clean(t["spec"], 700)))
                break
        print("  Have it fixed: board audit accept F%d --owner      No problem: board audit dismiss F%d --owner" % (f["id"], f["id"]))


def remember(con, ids, **what):
    with core.tx(con):
        st = state(con)
        for f in st["findings"]:
            if f["id"] in ids:
                f.update(what)
        save(con, st)


def decide(con, a):
    found = pick(con, a.what)
    if a.action == "dismiss":
        remember(con, [f["id"] for f in found], mark="dismissed")
        return print("DISMISSED: %s" % ", ".join("F%d %s" % (f["id"], f["title"]) for f in found))
    todo = []
    for f in found:
        if word(con, f) in OPEN + ("dismissed",):
            todo.append(f)
        else:
            print("F%d: %s already." % (f["id"], word(con, f)))
    text, ids = "", []  # one request for several findings: one plan, one approval
    for f in todo + [None]:
        more = "" if f is None else " F%d (%s) %s:%d %s. %s Fix: %s" % (f["id"], f["severity"], f["file"], f["here"] or f["line"], f["title"],
                                                                      f["problem"][:500], f["fix"][:300])
        if f is not None and f.get("proof") == "proven" and len(f["run"] + f["should_be"]) < 600:
            more += " It is fixed when this comes out: %s => %s" % (f["run"], f["should_be"])
        if f is not None:
            more += "".join(" Also: %s. %s" % (t, p[:300]) for t, p in f.get("also") or [])[:max(0, 1700 - len(more))]
        if ids and (f is None or len(text) + len(more) > 1700):
            project.file_request(con, argparse.Namespace(path="Audit findings. Check each one in the code first, then fix the cause:" + text), "owner")
            remember(con, ids, mark="accepted", request=con.execute("SELECT MAX(id) FROM plan_requests").fetchone()[0])
            text, ids = "", []
        if f is not None:
            text, ids = text + more, ids + [f["id"]]


def status(con):
    check(con)
    st = sync(con)
    if not st.get("choice"):
        print(ASK if finished(con) else "The audit phase is optional and comes after the last module; you are asked then.")
        print("  Yes: board audit start --owner      No: board audit skip --owner")
        return
    if st["choice"] == "skipped":
        return print("No audit: you skipped it. Start one: board audit start --owner")
    print("AUDIT, version %s of the project%s" % (st.get("n"), " (%s)" % st["commit"] if st.get("commit") else ""))
    for who, x in sorted((st.get("auditors") or {}).items()):
        print("  %s has read %d file(s) and %s" % (who, x["read"], "sent the report" if x["sent"] else "sent NO report yet"))
    left = st.get("unread") or []
    print("  %d of %d files are reviewed as they are now" % (st.get("files", 0) - len(left), st.get("files", 0)))
    if left:
        print("  NOT REVIEWED: %s%s" % (", ".join(left[:20]), " and %d more" % (len(left) - 20) if len(left) > 20 else ""))
        print("    An auditor that was stopped or gave up sends no report: its files stay here.\n"
              "    Go on: board audit start --owner, then %s, then in audit/agent: start 3 auditors" % UP)
    for f in ranked(st):
        print("    F%-3d %-8s  %-6s  %-18s  %s   (%s:%d)" % (f["id"], f["severity"], "proven" if f.get("proof") == "proven" else "seen", word(con, f),
                                                       f["title"] + (" (+%d more)" % len(f["also"]) if f.get("also") else ""), f["file"], f["here"] or f["line"]))
    for f in ranked(st):
        if f.get("run") and f.get("proof") == "seen" and not f.get("mark"):
            print("  F%d: its example could not be run, so nothing is proven. Why: board audit show F%d --owner" % (f["id"], f["id"]))
    if any(f.get("proof") != "proven" for f in ranked(st)):
        print("  proven: the board ran the auditor's example and got the wrong result. seen: only seen in the code.")
    no = sum(f.get("mark") == "refused" for f in st.get("findings") or [])
    if no:
        print("  %d refused: their example came out differently when the board ran it" % no)
    if st.get("findings"):
        print("  Read: board audit show F1 --owner     Then accept or dismiss: board audit accept F1 F2 --owner, or a whole grade: accept high")
    elif not left:
        print("  No findings.")


def wrap(orig):
    def cmd_audit(con, a, me):
        if not a.action and (me != "owner" or a.minutes):
            a.minutes = a.minutes or 120
            return orig(con, a, me)
        require_owner(me, "board audit %s" % (a.action or "status"))
        if a.action == "start":
            start(con, a)
        elif a.action == "skip":
            skip(con)
        elif a.action == "show":
            show(con, a)
        elif a.action in ("accept", "dismiss"):
            decide(con, a)
        else:
            status(con)
    return cmd_audit


def event_core(ev, tasks):
    return {"all_done": ASK, "audit_started": "the owner started the audit phase", "audit_skipped": "the owner skipped the audit phase",
            "audit_again": "everything is in main again: the audit has the new version"}.get(ev["kind"])


def register(sub):
    core.add_hook("event_text", event_core)
    core.add_hook("done", after_done)
    core.add_hook("pings", lambda evs, con, me: [e for e in evs if me == "owner" or not event_core(e, None)])  # not the agents' business
    sp = sub.choices["audit"]
    sp.add_argument("action", nargs="?", default="", choices=["", "status", "start", "skip", "show", "accept", "dismiss"])
    sp.add_argument("what", nargs="*", default=[])
    sp.add_argument("--all", action="store_true", help="owner: review every file again, also the unchanged ones")
    sp.add_argument("--note", default="", help="owner: what the auditors should know or look at first")
    sp.set_defaults(fn=wrap(sp.get_default("fn")))
