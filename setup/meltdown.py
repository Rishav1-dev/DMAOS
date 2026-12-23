#!/usr/bin/env python3
"""Meltdown: a tripwire for the hole nobody knows about.  MIT License (see LICENSE).

Used by boardd.py, as root. On by default; the owner: board meltdown on|off|status|clear --owner

The walls keep agents out. This file assumes that one of them has a bug and watches for what a break-in cannot hide.
Nothing is planted in the board: no bait, no fake key, no fake door. A refused attempt trips nothing, because the wall
held. What trips it, always from the kernel or from what the root service saw itself, never from what an agent writes:

  processes  Only root may start a program as another user. A program that changed its user, was started as somebody
             else by an agent, holds root's rights, or runs as root with the kernel mark every agent carries (netguard's
             filter; no process can ever take it off) got there through a hole.              Breaches, breach()
  programs   The board and its git users start git, ctags and a few helpers. The kernel holds every program start of
             theirs until root allows it; anything else is refused and trips.                   execguard.py
  ledger     The root service knows who gave each command and which checks really ran. Work done in the name of
             someone who gave no command, a check result without a run, finished work without a review or without its
             tests means the board was made to lie. So does a changed old entry, and an approved check, an approved
             plan, a rule or an identity that changes without a command of the owner.             Ledger
  owner      The owner credential is proven twice: by the board's hash and by a key only the credential can make.
             If the two disagree, somebody made themselves an owner.                            proof()

One breach locks everything: running commands, checks and pushes are killed, so is the intruder, and the agents' IDs and
the GitHub token are sealed with a key only the owner's credential can make. So root cannot unlock the board: deleting
the lock leaves the IDs and the token sealed. Root in the container can still destroy a board or build a new one.

Files next to board.env, root only: LOCKDOWN (the lock), meltdown.log (evidence, also in `docker logs`), sealed.json,
owner.pub (the seal's public half), watching (the live watcher); monologue.txt replaces the text for the agent. identities.db: who is
who, for all projects (board_identity.py); the board's service may read it."""
import contextlib
import base64
import grp
import hashlib
import hmac
import json
import os
import pwd
import secrets
import select
import signal
import sqlite3
import struct
import sys
import tempfile
import time

MAX_LOG = 1024 * 1024
UNLOCK = "board meltdown clear --owner"
LOOK_LEDGER = 0.1
LOOK, LOOK_ALL = 0.02, 0.5          # seconds between two looks for new and changed programs / at everything
SETTLE = 5.0                        # seconds setpriv may take to become another user, and an ID its file
SLACK = 0.3                         # seconds of tolerance between two clock readings of one command
NEAR = 0.02                         # ... where nothing but the reading itself can be off: was the command there when it was written?
WRITES = {  # what lets work through or gives powers, and the only commands that write it (all others: any command)
    "pass": ("pass", "fail"), "done": ("done", "pass", "fail", "push"), "submit": ("submit", "done"),
    "approve": ("approve",), "plan_approved": ("plan",), "spec_set": ("plan",), "check": ("check",)}
NAMED = ("pass", "submit")          # ... and only for a task or module that the command named
OWNED = {"check": ("check", "plan"), "plan": ("plan",), "setting": ("setting", "plan")}  # what only the owner decides
RULES = ("phase", "spec", "agents", "claim_unit", "cross_module", "auto_balance", "early_start", "run_test", "review_example",
         "fresh_review", "review_again")
LOOK_THREADS = 0.1
HARMLESS = 1 << 10 | 1 << 13        # rights any program may hold: low ports and ping
MONOLOGUE = """Hi, my name is dmaos secure, and I'm the head of security here at DMAOS.
If you're seeing this, you must be very, very lost.
Let's be honest, you're not supposed to be here.
This is the single most high-security, high-clearance section
of the whole board. When someone finds you down here,
you will be terminated.

And before you get any ideas, don't think you can just sneak away either.
No, the second you logged in here, it set off an alarm.
So if anyone's home, they know exactly where you are.
Pretty nifty, huh?

Security is very important to us here.
If I were you, I'd start running."""


# ------------------------------------------------------------------ files

def folder(conf):
    return os.path.dirname(os.path.abspath(conf))


def path(conf, name):
    """The owner's key stands next to board.env. Everything else too, unless board.env names a STATE_DIR: with compose
    the owner's two files are on a volume of their own, which the board's container can only read."""
    return os.path.join(folder(conf) if name == "owner.pub" else settings(conf).get("STATE_DIR") or folder(conf), name)


def from_pc(conf):
    """True when nobody in this container, not even root, can write board.env and the owner's key: what changes there
    was changed by the owner, from the PC (docker compose run --rm setup)."""
    try:
        return bool(os.statvfs(folder(conf)).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def separate(conf):
    return bool(settings(conf).get("STATE_DIR"))


def unlock_with(conf):
    return "docker compose run --rm setup unlock     (on your PC, in the DMAOS folder)" if separate(conf) else UNLOCK


def settings(conf):
    out = {}
    try:
        with open(conf, encoding="utf-8") as f:
            for line in f:
                k, eq, v = line.strip().partition("=")
                if eq and not k.startswith("#"):
                    out[k] = v.strip().strip('"')
    except OSError:
        pass
    return out


def enabled(conf):
    return settings(conf).get("MELTDOWN") != "off"


def there(p):
    try:
        os.lstat(p)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def locked(conf):
    """Also when only the seal is left: deleting the lock file unlocks nothing."""
    return there(path(conf, "LOCKDOWN")) or there(path(conf, "sealed.json"))


def lock_deleted(conf):
    """The lock is gone but the seal is still there: not the owner, who takes the seal away first and the lock last. Asked
    in this order, so an unlock that happens right now is never mistaken for it."""
    return not there(path(conf, "LOCKDOWN")) and there(path(conf, "sealed.json"))


def read_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def facts(conf):
    return read_json(path(conf, "LOCKDOWN"))


def write(target, text, mode):
    """Atomic; a link planted at the target is replaced, never followed."""
    fd, tmp = tempfile.mkstemp(prefix=".meltdown.", dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise


# ------------------------------------------------------------------ processes: who may run as whom

def proc(pid, only=None, tid=None):
    """One process (or one thread of it) as the kernel shows it, or None. only: letters of the states that count. caps:
    root's rights, also those a program only holds back and could switch on at any moment."""
    at = "/proc/%d" % pid if tid is None else "/proc/%d/task/%d" % (pid, tid)
    try:
        with open(at + "/stat", encoding="utf-8", errors="replace") as f:
            rest = f.read().rpartition(")")[2].split()
        if rest[0] in "ZX" or (only and rest[0] not in only):  # Z, X: dead already
            return None
        start = int(rest[19])
        with open(at + "/status", encoding="utf-8", errors="replace") as f:
            s = dict(x.rstrip("\n").split(":\t", 1) for x in f if ":\t" in x)
        if s.get("State", "R")[0] in "ZX":  # it ended between the two looks: the kernel shows it without its parent
            return None
        uids = [int(x) for x in s["Uid"].split()]
        return {"pid": pid, "ppid": int(s["PPid"]), "start": start, "name": s["Name"], "uid": uids[1], "uids": uids,
                "marks": int(s.get("Seccomp_filters", 0)), "caps": int(s.get("CapEff", "0"), 16) | int(s.get("CapPrm", "0"), 16)}
    except (OSError, ValueError, IndexError, KeyError):
        return None


def lineage(pid):
    """A process and its living ancestors. A parent that started after its child is a reused pid: stop there."""
    out = []
    while pid > 0 and len(out) < 40:
        p = proc(pid)
        if not p or (out and p["start"] > out[-1]["start"]):
            break
        out.append(p)
        pid = p["ppid"]
    return out


def cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return [x.decode("utf-8", "replace") for x in f.read(4000).split(b"\0") if x]
    except OSError:
        return []


def user_of(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return "uid %s" % uid


class Who:
    """The users of this install, the service's own process and how many kernel filters a clean process has."""

    def __init__(self, conf, service):
        self.conf, self.service = conf, service
        self.base = (proc(service) or {}).get("marks", 0)
        self.stamp = None
        self.refresh()

    def refresh(self):
        stamp = tuple(os.stat(p).st_mtime_ns for p in (self.conf, "/etc/passwd", "/etc/group"))
        if stamp == self.stamp:
            return
        self.stamp, self.c = stamp, settings(self.conf)
        names = {x.strip() for x in self.c.get("ALLOWED_USERS", "").split(",") if x.strip()}
        try:
            names |= set(grp.getgrnam(self.c.get("USERS_GROUP", "boardusers")).gr_mem)
        except KeyError:
            pass
        self.agents, self.shells, self.staff = {}, {}, {}
        for n in names:
            for into, u in ((self.agents, n), (self.shells, n + "-run")):
                try:
                    into[pwd.getpwnam(u).pw_uid] = u
                except KeyError:
                    pass
        for k, d in (("SERVICE_USER", "boardsvc"), ("GIT_USER", "gitsvc"), ("SYNC_USER", "gitsync"), ("SANDBOX_USER", "sandbox")):
            try:
                self.staff[pwd.getpwnam(self.c.get(k) or d).pw_uid] = self.c.get(k) or d
            except KeyError:
                pass
        for d in (self.agents, self.shells, self.staff):
            d.pop(0, None)

    def is_agent(self, uid):
        return uid in self.agents or uid in self.shells

    def agent_of(self, uid):
        """The user an agent calls the board as: its shell runs as another one."""
        name = self.shells.get(uid, "")[:-4]
        return next((u for u, n in self.agents.items() if n == name), uid)

    def behind(self, chain):
        """The agent a breach comes from: the user before the last change, or None."""
        p = chain[0]
        uids = [p["was"]] if "was" in p else []
        uids += [x["uid"] for x in chain if x["uid"] != p["uid"]] + [p["uid"]]
        return next((self.agent_of(u) for u in uids if self.is_agent(u)), None)


def breach(chain, w):
    """Why the first process of the chain cannot be there by the rules, or None. The chain: it and its ancestors."""
    p, uid = chain[0], chain[0]["uid"]
    for child, parent in zip(chain, chain[1:]):
        if parent["uid"] != 0 and child["uid"] != parent["uid"] and \
                w.shells.get(child["uid"]) != w.agents.get(parent["uid"], "?") + "-run":  # an agent's own shell helper
            return "a program of %s started another one as %s" % (user_of(parent["uid"]), user_of(child["uid"]))
    if uid != 0 and p["caps"] & ~HARMLESS and (w.is_agent(uid) or uid in w.staff):
        return "a program of %s holds root's rights" % user_of(uid)
    if p["marks"] > w.base and not w.is_agent(uid):
        inside = any(x["pid"] == w.service for x in chain[1:])
        by_owner = any(x["uid"] == 0 and x["pid"] != 1 and x["marks"] <= w.base for x in chain[1:])
        if (uid == 0 and (inside or not by_owner)) or (uid in w.staff and not inside and not by_owner):
            return "a program with an agent's mark runs as %s" % user_of(uid)
    if len(chain) > 1 and uid in w.staff and chain[1]["uid"] == uid and p["name"] not in ("git", "ctags") \
            and not p["name"].startswith(("python", "ctags")) and cmdline(chain[1]["pid"])[2:3] == ["serve"]:
        return "the dashboard started a program (%s)" % p["name"]
    return None


class Breaches:
    """Looks at the processes of the container, and remembers where each one came from after its parent is gone."""

    def __init__(self, w):
        self.w, self.known, self.threads = w, {}, 0.0

    def look(self, everything):
        """-> [(reason, chain)]"""
        now, out = time.monotonic(), []
        pids = {int(x) for x in os.listdir("/proc") if x.isdigit()}
        for gone in self.known.keys() - pids:
            del self.known[gone]
        for pid in sorted(pids if everything else self._due(pids)):
            p, old = proc(pid), self.known.get(pid)
            if not p:
                continue
            if old and old["start"] != p["start"]:
                old = None
            why = None
            if old:
                if old["uid"] not in (0, p["uid"]):
                    why = "a running program changed from %s to %s" % (user_of(old["uid"]), user_of(p["uid"]))
                    p["was"] = old["uid"]
                old.update(p)
                p = old
            else:
                up = self._parent(p)
                q = proc(pid) if p["uid"] == 0 else None
                if q and q["start"] == p["start"]:
                    p = q  # read again after its parent: root's child is never compared with what its parent became later
                p["parent"] = up
                self.known[pid] = p
            chain = [p]
            while chain[-1].get("parent") and len(chain) < 40:
                chain.append(chain[-1]["parent"])
            why = why or breach(chain, self.w)
            mixed = p["uid"] != 0 and len(set(p["uids"])) > 1
            by_root = len(chain) == 1 or chain[1]["uid"] == 0
            if why and "was" not in p and p["uid"] != 0 and by_root and not p.get("settled") and why.endswith("holds root's rights"):
                # root is starting a program as somebody else with setpriv or su: a moment, not a state
                p.setdefault("odd", now)
                why = why if now - p["odd"] > SETTLE else None
            elif not why and mixed:
                p.setdefault("odd", now)
                if now - p["odd"] > SETTLE:
                    why = "a program of %s holds a second user" % user_of(p["uid"])
            elif not why:
                p.pop("odd", None)
                p["settled"] = p["uid"] != 0
            if why and not p.get("told"):
                p["told"] = True
                out.append((why, self._plain(chain)))
        if everything or now - self.threads >= LOOK_THREADS:
            self.threads = now
            for p in [x for x in self.known.values() if x.get("settled") and not x.get("told")]:
                why = self._threads(p, everything)
                p["split"] = p.get("split", 0) + 1 if why else 0
                if p["split"] >= 2:  # once may be root becoming somebody else: the threads follow one after the other
                    p["told"] = True
                    chain = [p]
                    while chain[-1].get("parent") and len(chain) < 40:
                        chain.append(chain[-1]["parent"])
                    out.append((why, self._plain(chain)))
        return out

    @staticmethod
    def _plain(chain):
        return [{k: v for k, v in x.items() if k not in ("parent", "odd", "told", "settled", "split")} for x in chain]

    def _threads(self, p, everything):
        """The kernel changes users thread by thread, and /proc/PID shows only the first one."""
        top = "/proc/%d/task" % p["pid"]
        try:
            if os.stat(top).st_nlink <= 3:  # two of its own and one per thread
                return None
            for tid in os.listdir(top):
                if int(tid) == p["pid"] or not (everything or p.get("split") or os.stat(top + "/" + tid).st_uid != p["uid"]):
                    continue
                t = proc(p["pid"], tid=int(tid))
                if t and t["uid"] != p["uid"]:
                    return "a thread of a program of %s runs as %s" % (user_of(p["uid"]), user_of(t["uid"]))
                if t and t["caps"] & ~HARMLESS & ~p["caps"]:
                    return "a thread of a program of %s holds root's rights" % user_of(p["uid"])
        except OSError:
            pass
        return None

    def _due(self, pids):
        """Who is looked at now: whoever is new or became somebody else, and what the latter had started before."""
        moved = {x for x in pids if self._moved(x)}
        turned = {id(self.known[x]) for x in moved if x in self.known}
        return moved | {x for x, p in self.known.items() if turned and id(p.get("parent")) in turned}

    def _moved(self, pid):
        """New, or its folder in /proc no longer belongs to the user it had: one cheap question per program."""
        try:
            return pid not in self.known or os.stat("/proc/%d" % pid).st_uid != self.known[pid]["uid"]
        except OSError:
            return False

    def _parent(self, p):
        q = self.known.get(p["ppid"]) or (proc(p["ppid"]) if p["ppid"] else None)
        return q if q and q["start"] <= p["start"] else None


def kill_tree(pid):
    """An intruder and everything it started. Never pid 1, the service or this process."""
    kids = {}
    for x in os.listdir("/proc"):
        p = proc(int(x)) if x.isdigit() else None
        if p:
            kids.setdefault(p["ppid"], []).append(p["pid"])
    todo, found = [pid], []
    while todo:
        x = todo.pop()
        if x > 1 and x not in found and x not in (os.getpid(), os.getppid()):
            found.append(x)
            todo += kids.get(x, [])
    for x in found:
        try:
            os.kill(x, signal.SIGKILL)
        except OSError:
            pass


def halt(service):
    """Stops what the service is running for anyone: board commands, checks, git. The root handlers stay and answer."""
    for x in os.listdir("/proc"):
        p = proc(int(x)) if x.isdigit() else None
        if p and p["uid"] != 0 and any(a["pid"] == service for a in lineage(p["pid"])[1:]):
            try:
                os.kill(p["pid"], signal.SIGKILL)
            except OSError:
                pass


# ------------------------------------------------------------------ ledger: did it happen the way it is written?

def tell(pipe, what, **k):
    """From a handler of the root service to the watcher: one short line, written in one piece."""
    os.write(pipe, (json.dumps(dict(k, what=what, now=time.monotonic())) + "\n").encode())


class Seen:
    """What the root service saw itself: who gave a command when, and which check really ran for which command. All by the
    clock nobody can set (time.monotonic)."""

    def __init__(self, pipe=None):
        self.pipe, self.rest, self.asked, self.ran, self.owner = pipe, b"", {}, [], None

    def take(self):
        while self.pipe is not None and select.select([self.pipe], [], [], 0)[0]:
            self.rest += os.read(self.pipe, 65536)
        *lines, self.rest = self.rest.split(b"\n")
        for m in map(json.loads, lines):
            if m["what"] == "start":
                self.asked[m["id"]] = [m["who"], m["uid"], m["now"], None, m["cmd"], m.get("words")]
            elif m["what"] == "end" and m["id"] in self.asked:
                self.asked[m["id"]][3] = m["now"]
            elif m["what"] == "owner":  # the owner switched it on or off
                self.owner = (m["on"], m["pub"])
            elif m["what"] == "ran":
                self.ran.append((m["id"], m["now"], m["rc"], m["secs"]))
        old = time.monotonic() - 4000  # longer than a check may take
        self.asked = {k: v for k, v in self.asked.items() if v[3] is None or v[3] > old}
        self.ran = [x for x in self.ran if x[1] > old]

    def active(self, since, at=None, slack=SLACK):
        """Who had which command running after `since`, and at the moment `at`: [(name, uid, command, id)]"""
        return [(w, u, c, i) for i, (w, u, s, e, c, _) in self.asked.items() if (e is None or e + slack >= since) and
                (at is None or (s - slack <= at and (e is None or e + slack >= at)))]

    def named(self, i, *names):
        words = self.asked[i][5]
        return words is None or not {n.upper() for n in names if n}.isdisjoint(words)

    def behind(self, since, at=None):
        """The agent (its uid) that did what was written then, when it can only be one."""
        for slack in (0, SLACK):
            uids = {u for _, u, _, _ in self.active(since, at, slack) if u}
            if uids:
                return uids.pop() if len(uids) == 1 else None
        return None


def gap(con, t):
    """What a passed or finished task lacks by the board's own rules, or None."""
    def last(kinds, before=1 << 62):
        return con.execute("SELECT id, ts, actor FROM events WHERE task=? AND id<? AND kind IN (%s) ORDER BY id DESC LIMIT 1"
                           % ",".join("?" * len(kinds)), (t["id"], before, *kinds)).fetchone()
    if t["status"] == "done":
        done = last(["done"])
        if done and done["actor"] == "owner":
            return None
        if not done:
            return "it was finished without a command"
    ok, sent = last(["pass"]), last(["submit", "claim", "again"])
    freed = con.execute("SELECT MAX(id) FROM events WHERE kind='unlock'").fetchone()[0]  # a break-in can have forged what is older
    if not ok or ok["id"] < (freed or 0) or ok["actor"] in (None, "", "board") or (sent and sent["id"] > ok["id"]):
        return None if t["status"] == "done" and json.loads(t["files"] or "[]") == [] else "nobody reviewed it"
    if ok["actor"] == "owner":
        return None
    if ok["actor"] == t["owner"] and not con.execute(
            "SELECT 1 FROM events WHERE kind='author_review' AND actor=?", (ok["actor"],)).fetchone():
        return "%s passed the own work" % ok["actor"]
    begun = last(["test"], ok["id"])
    later = {n for r in con.execute("SELECT detail FROM events WHERE task=? AND id>? AND kind='check' AND actor='owner'",
                                    (t["id"], ok["id"])) for n in json.loads(r["detail"]).get("n", [])}
    for r in con.execute("SELECT n FROM checks WHERE task=? AND approved=1 AND cmd != ''", (t["id"],)).fetchall():
        if r["n"] in later:  # the owner's change came after the review
            continue
        since = (t["id"], r["n"], (begun["ts"] if begun else 0) - SLACK)
        run = con.execute("SELECT rc FROM check_runs WHERE task=? AND n=? AND ts>=? AND ts<=? ORDER BY id DESC LIMIT 1",
                          (*since, ok["ts"] + SLACK)).fetchone() or \
            con.execute("SELECT rc FROM check_runs WHERE task=? AND n=? AND ts>=? ORDER BY id DESC LIMIT 1", since).fetchone()  # the clock was set back
        if not run or run["rc"] != 0:
            return "it passed without its check %d" % r["n"]
    return None


def overlap(at, took, end, secs):
    """Seconds that a check the service ran (it ended `at`) and an entry of the ledger have in common; below 0: apart.
    secs below took: the clock was set back while the check ran, so the entry's own start means nothing."""
    return min(at, end) - max(at - took, end - max(secs, took))


def words(argv):
    """What a command names, for Seen.named: tasks and modules, wherever they stand. None: too much to tell."""
    out = [x.upper() for x in argv[1:] if len(x) <= 80 and not x.startswith("-")]
    return out if len(json.dumps(out)) < 3000 else None


def wall():
    """How far the clock on the wall (time.time) is ahead of the one nobody can set (time.monotonic)."""
    best = None
    for _ in range(20):
        a, w, b = time.monotonic(), time.time(), time.monotonic()
        if best is None or b - a < best[0]:
            best = (b - a, w - (a + b) / 2)
        if best[0] < 0.001:  # not interrupted in between
            break
    return best[1]


def open_db(db):
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=3, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con


class Ledger:
    """What the board has written, compared with what the root service saw. It starts from what is there at that moment;
    the service takes no command before that (boardd.start_watcher)."""

    def __init__(self, conf, db):
        self.read, self.clock = time.monotonic(), wall()
        self.conf, self.db, self.con = conf, db, open_db(db)
        self.people = open_db(path(conf, "identities.db"))
        self.inodes = self.files()
        self.version = self.people_version = None
        self.ids, self.bad_id = {}, {}
        self.store, self.store_at, self.odd = {}, 0.0, set()  # every file is new: it has to fit the list first
        self.con.execute("BEGIN")
        try:
            self.ev, self.run, self.done = self._max("events"), self._max("check_runs"), self._finished()
            self.tasks, self.owned = self._tasks(), self._owned()
            self.past_to, self.past, self.past_due, self.unsure = (self.ev, self.run), self._past(self.ev, self.run), 0.0, False
        finally:
            self.con.execute("COMMIT")

    def files(self):
        return [os.stat(p).st_ino for p in (self.db, path(self.conf, "identities.db"))]

    def _max(self, table):
        return self.con.execute("SELECT COALESCE(MAX(id),0) FROM %s" % table).fetchone()[0]

    def _finished(self):
        return {r["id"]: r["status"] for r in self.con.execute("SELECT id, status FROM tasks WHERE status IN ('passed','done')")}

    def _tasks(self):
        return {r["id"] for r in self.con.execute("SELECT id FROM tasks")}

    def _owned(self):
        """What only the owner decides: the approved checks and plans, and the rules."""
        out = {("check", r["task"], r["n"]): (r["text"], r["cmd"])
               for r in self.con.execute("SELECT task, n, text, cmd FROM checks WHERE approved=1")}
        out.update({("plan", r["id"], 0): r["text"] for r in self.con.execute("SELECT id, text FROM plans WHERE status='approved'")})
        out.update({("setting", r["key"], 0): r["value"] for r in self.con.execute(
            "SELECT key, value FROM settings WHERE key IN (%s)" % ",".join("?" * len(RULES)), RULES)})
        return out

    def _past(self, ev, run):
        """What was written up to here, as two numbers: old entries never change. (A new task gets its final name right
        after its "add": there the name is left out.)"""
        return [hashlib.blake2b(("%s" % self.con.execute(
            "SELECT group_concat(line, char(10)) FROM (SELECT %s AS line FROM %s ORDER BY id)" % (line, rows), (upto,)).fetchone()[0]).encode()).digest()
            for line, rows, upto in (
                ("id||' '||ts||' '||ifnull(actor,'')||' '||kind||' '||CASE kind WHEN 'add' THEN '' ELSE ifnull(task,'') END"
                 "||CASE kind WHEN 'check' THEN detail ELSE '' END", "events WHERE id<=?", ev),
                ("id||' '||ts||' '||task||' '||n||' '||rc||' '||ifnull(by_agent,'')", "check_runs WHERE id<=?", run))]

    def look(self, seen):
        """-> [(reason, uid of an agent or None)] for everything written since the last look."""
        t = time.monotonic()  # before reading: what is written from here on is for the next look
        clock, was = wall(), self.clock
        v = self.con.execute("PRAGMA data_version").fetchone()[0]
        p = self.people.execute("PRAGMA data_version").fetchone()[0]
        out = self._identities(seen, self.read) if self.bad_id or (v, p) != (self.version, self.people_version) else []
        self.people_version = p
        out = out or self._id_files(seen, t)
        if v == self.version and not (self.unsure and t >= self.past_due):
            self.read, self.clock = t, clock
            return out
        self.con.execute("BEGIN")
        try:
            events = self.con.execute("SELECT id, ts, actor, kind, task FROM events WHERE id>? ORDER BY id", (self.ev,)).fetchall()
            runs = self.con.execute(
                "SELECT id, task, n, ts, rc, secs, by_agent, n=0 OR (n>0 AND NOT EXISTS (SELECT 1 FROM checks c WHERE c.task=check_runs.task "
                "AND c.n=check_runs.n AND c.cmd LIKE '%=>%')) AS plain FROM check_runs WHERE id>? ORDER BY id", (self.run,)).fetchall()
            now, tasks, owned = self._finished(), self._tasks(), self._owned()
            module = {r["id"]: r["module"] for r in self.con.execute("SELECT id, module FROM tasks")} if events else {}
            new = [x for x in now if self.done.get(x) != now[x]]
            gaps = [(x, gap(self.con, self.con.execute("SELECT * FROM tasks WHERE id=?", (x,)).fetchone())) for x in new]
            early = {(r["task"], r["actor"]) for r in self.con.execute("SELECT task, actor FROM events WHERE kind='written'")}
            ev, run = max([self.ev] + [e["id"] for e in events]), max([self.run] + [r["id"] for r in runs])
            past = None
            if new or t >= self.past_due:  # a long history takes some ms: at most a twentieth of the time goes into it
                begun = time.monotonic()
                past, ahead = self._past(*self.past_to), self._past(ev, run)
                self.past_due = t + 20 * (time.monotonic() - begun)
        finally:
            self.con.execute("COMMIT")
        seen.take()  # after the read: whoever wrote it had asked before
        # a clock that was set between two looks says nothing about when; that the command was there still counts
        when = (lambda ts: None) if abs(clock - was) > 0.1 else (lambda ts: ts - clock)
        near = NEAR + min(abs(clock - was), 0.1)
        for e in events:
            who = (e["actor"] or "board").split(".")[0]
            may = WRITES.get(e["kind"])
            if (who == "board" and not may) or e["kind"] in ("project_paused", "project_resumed") or \
                    (e["kind"] == "submit" and (e["task"], e["actor"]) in early):  # the board submits early work itself
                continue
            if not any(w == who and (not may or c in may) and (e["kind"] not in NAMED or seen.named(i, e["task"], module.get(e["task"])))
                       for w, _, c, i in seen.active(self.read, when(e["ts"]), near)):
                out.append(("the ledger says that %s did \"%s\", but %s gave no such command%s" % (
                    e["actor"], e["kind"], who, " (%s)" % e["task"] if e["task"] else ""),
                            seen.behind(self.read, when(e["ts"]))))
        for r in runs:
            if r["rc"] != 0:
                continue
            secs = r["secs"] or 0
            end, who = when(r["ts"] + (secs if r["n"] == -1 else 0)), (r["by_agent"] or "").split(".")[0]  # -1: written with its start
            mine = {i for w, _, _, i in seen.active(self.read) if w == who}
            ran = {}  # of each command: the run that fits this entry's time best (its neighbours only touch it)
            for i, at, rc, took in seen.ran:
                fits = 0.0 if end is None else overlap(at, took, end, secs)
                if i in mine and fits > -0.02 and (i not in ran or fits >= ran[i][0]):
                    ran[i] = (fits, rc)
            if not ran or (r["plain"] and 0 not in [rc for _, rc in ran.values()]):
                out.append(("the ledger says that a check of %s passed, but %s" % (
                    r["task"], "it failed" if ran else "no check ran"), seen.behind(self.read, end)))
        for x, why in gaps:
            if why:
                out.append(("%s counts as %s, but %s" % (x, now[x], why), seen.behind(self.read)))
        out += [("%s was approved or changed, but the owner gave no such command" % x, seen.behind(self.read))
                for x in self._decided(seen, owned, tasks)]
        if past:
            out += [(text, seen.behind(self.read)) for text, old, is_now in zip(
                ("an old entry of the ledger was changed", "the record of a check that ran before was changed"), self.past, past) if old != is_now]
            self.past, self.past_to = ahead, (ev, run)
        self.unsure = not past
        self.ev, self.run, self.done, self.tasks, self.owned = ev, run, now, tasks, owned
        self.version, self.read, self.clock = v, t, clock
        return out

    def _decided(self, seen, owned, tasks):
        """What changed of the owner's decisions without a command of the owner."""
        was = self.owned
        if owned == was or not (changed := sorted(k for k in was.keys() | owned.keys() if was.get(k) != owned.get(k))):
            return []
        checks = {v for k, v in was.items() if k[0] == "check"}
        parts = {v for k, v in owned.items() if k[0] == "check" and k[1] in tasks - self.tasks}
        cmds = {c for w, _, c, _ in seen.active(self.read) if w == "owner"}
        out = []
        for kind, name, n in changed:
            old, new = was.get((kind, name, n)), owned.get((kind, name, n))
            if kind == "check" and (new in checks if old is None else new is None and old in parts):
                continue  # a bug's fix gets the checks of the work it repairs, a new part of a task takes its checks along
            if name == "claim_unit" and old is None or cmds.intersection(OWNED[kind]):
                continue  # claim_unit: an older board gets it at its first command
            out.append({"check": "a check of %s", "plan": "a plan%.0s", "setting": "the setting %s"}[kind] % name)
        return list(dict.fromkeys(out))

    def _store(self):
        """The IDs in the root-only folder, as hashes."""
        top, out = settings(self.conf).get("ID_DIR", ""), {}
        for n in os.listdir(top) if os.path.isdir(top) else []:
            if n.endswith(".id"):
                with contextlib.suppress(FileNotFoundError), open(os.path.join(top, n), "rb") as f:
                    out[n] = hashlib.sha256(f.read().strip()).digest()
        return out

    def _id_files(self, seen, t):
        if t - self.store_at < LOOK_ALL:
            return []
        was, now = self.store, self._store()
        want = {"%s.id" % user: known for known, user in self.ids.values()}
        odd = {n for n in now if n not in was and n in want and now[n].hex() != want[n]}  # new (the seal had them): not the list's
        since, self.store, self.store_at = self.store_at, {n: now[n] for n in now if n not in odd}, t
        bad = sorted(n[:-3] for n in {n for n in was if now.get(n) != was[n]} | (odd & self.odd))  # twice: the list may be on its way
        self.odd = odd
        if not bad:
            return []
        seen.take()
        if locked(self.conf) or any(w == "owner" and c == "admin" for w, _, c, _ in seen.active(since)):
            return []  # locked: the seal took them
        return [("the ID file of %s was changed, but the owner gave no such command" % n, None) for n in bad]

    def _identities(self, seen, last):
        """Only the owner's command changes who is who, so root cannot do it either, not even list and ID file together.
        Also: an agent's hash must fit its ID in the root-only store, and the owner's the one the owner proved."""
        out, now, store = [], time.monotonic(), settings(self.conf).get("ID_DIR", "")
        ours = from_pc(self.conf)  # a new owner credential comes from the PC: the list then only has to follow the key
        rows = self.people.execute("SELECT name, id_hash, os_user FROM identities").fetchall()
        seen.take()  # after the read: whoever changed it had asked before
        was, self.ids = self.ids, {r["name"]: (r["id_hash"], r["os_user"]) for r in rows}
        if not any(w == "owner" and c == "admin" for w, _, c, _ in seen.active(last)):
            out = [("the identity of %s was changed, but the owner gave no such command" % n, None)
                   for n in was if self.ids.get(n) != was[n] and not (ours and n == "owner")]
        if out:
            return out
        for r in rows:
            if r["name"] == "owner":
                want = read_json(path(self.conf, "owner.pub")).get("hash", r["id_hash"])
            else:
                try:
                    with open(os.path.join(store, "%s.id" % os.path.basename(r["os_user"] or "?")), encoding="utf-8") as f:
                        want = hashlib.sha256(f.read().strip().encode()).hexdigest()
                except OSError:
                    continue
            if want == r["id_hash"]:
                self.bad_id.pop(r["name"], None)
            elif now - self.bad_id.setdefault(r["name"], now) > (0 if r["name"] == "owner" and not ours else SETTLE):
                out.append(("the identity of %s was changed in the ledger" % r["name"], None))
        return out


def unreviewed(db, key, held=(), held_at=0.0, by_owner=False):
    """Why the work held under this key (a module or one task) may not go to main, or None. The last look before main,
    also when the owner approves it: the owner sees what the board shows. held: the files on their way; held_at: when
    their copy was made. Raises OSError when it only has to be refused."""
    try:
        with contextlib.closing(open_db(db)) as con:
            rows = con.execute("SELECT * FROM tasks WHERE (module=? OR id=?) AND status='passed'", (key, key)).fetchall()
            if not rows and by_owner:  # an older board let its reviewer call it done while the push still waited
                left = con.execute("SELECT ids FROM pushes WHERE key=? AND state IN ('gated', 'held', 'sending')", (key,)).fetchone()
                rows = [r for x in (json.loads(left["ids"]) if left else [])
                        for r in con.execute("SELECT * FROM tasks WHERE id=? AND status='done'", (x,))]
            if not rows and by_owner:  # board done T --no-review --owner: the owner's own work
                rows = con.execute("SELECT * FROM tasks WHERE id=? AND status='claimed' AND owner='owner'", (key,)).fetchall()
                took = con.execute("SELECT actor FROM events WHERE task=? AND kind='claim' ORDER BY id DESC LIMIT 1", (key,)).fetchone()
                why = None if rows and took and took["actor"] == "owner" else "nothing of %s passed a review" % key
                held_at = 0.0
            else:
                why = next(("%s: %s" % (t["id"], g) for t, g in ((t, gap(con, t)) for t in rows) if g), None) if rows else \
                    "nothing of %s passed a review" % key
            passes = [con.execute("SELECT ts, actor FROM events WHERE task=? AND kind='pass' ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
                      for t in rows]
    except sqlite3.Error as e:  # no answer is not a yes, and not a break-in either
        raise OSError("the last check before main cannot read the board (%s): nothing was pushed" % e)
    if why:
        return why
    ours = [x.rstrip("/") for t in rows for x in json.loads(t["files"] or "[]") + json.loads(t["changed"] or "[]")]
    other = [f for f in held if not any(d in (f, ".") or f.startswith(d + "/") for d in ours)]
    if other:
        return "%s belongs to no reviewed task of %s" % (other[0], key)
    if held_at and all(p and p["actor"] != "owner" for p in passes) and held_at > max(p["ts"] for p in passes) + SLACK:
        raise OSError("the copy of %s that waits for main was made after its review: send it back and review it again" % key)
    return None


# ------------------------------------------------------------------ the owner's key: seals without a secret, opens with one

# RFC 3526, group 14 (2048 bit). The credential makes the private half (scrypt); only the public half is on disk, so the
# service can seal at any moment and nothing in the container can open it (Diffie-Hellman, then HMAC-SHA256 as a stream
# cipher and as the tag). Standard library only.
P = int("FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B"
        "302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F24117C4B1FE6"
        "49286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD961C62F356208552BB9ED529077096966D"
        "670C354E4ABC9804F1746C08CA18217C32905E462E36CE3BE39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF695581718"
        "3995497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)


def private(credential, salt):
    return int.from_bytes(hashlib.scrypt(credential.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32), "big")


def box(shared, once, data, tag=None):
    """Seals (tag=None -> (sealed, tag)) or opens (-> data, or None when it was changed)."""
    k = hashlib.sha256(b"dmaos seal" + shared.to_bytes(256, "big") + once.to_bytes(256, "big")).digest()
    enc, mac = hmac.digest(k, b"encrypt", "sha256"), hmac.digest(k, b"check", "sha256")
    if tag is not None and not hmac.compare_digest(tag, hmac.digest(mac, data, "sha256")):
        return None
    pad = b"".join(hmac.digest(enc, struct.pack(">Q", i), "sha256") for i in range(len(data) // 32 + 1))
    out = bytes(a ^ b for a, b in zip(data, pad))
    return (out, hmac.digest(mac, out, "sha256")) if tag is None else out


def secrets_of(conf):
    """The files an unlocked board cannot work without: every agent's ID and every project's GitHub token."""
    c = settings(conf)
    ids = c.get("ID_DIR", "")
    out = [os.path.join(ids, n) for n in sorted(os.listdir(ids)) if n.endswith(".id")] if os.path.isdir(ids) else []
    dirs = [c.get("GIT_CONF_DIR", "/etc/dmaos/git")]
    top = c.get("PROJECTS_CONF", "/etc/dmaos/projects")
    dirs += [os.path.join(top, n, "git") for n in sorted(os.listdir(top))] if os.path.isdir(top) else []
    return out + [os.path.join(d, "token") for d in dirs if os.path.isfile(os.path.join(d, "token"))]


def seal(conf):
    """Locks the secrets away. The originals go only after the sealed copy is on the disk."""
    pub = read_json(path(conf, "owner.pub"))
    if not pub or there(path(conf, "sealed.json")):
        return False
    files = {}
    for p in secrets_of(conf):
        with open(p, "rb") as f:
            st = os.fstat(f.fileno())
            files[p] = [st.st_mode & 0o7777, st.st_uid, st.st_gid, base64.b64encode(f.read()).decode()]
    e = secrets.randbits(256)
    once = pow(2, e, P)
    data, tag = box(pow(int(pub["key"], 16), e, P), once, json.dumps(files).encode())
    write(path(conf, "sealed.json"), json.dumps({"once": "%x" % once, "data": base64.b64encode(data).decode(), "tag": tag.hex()}), 0o600)
    for p in files:
        os.unlink(p)
    return True


def unseal(conf, credential):
    """-> an error text, or None when everything is back in its place."""
    s, pub = read_json(path(conf, "sealed.json")), read_json(path(conf, "owner.pub"))
    if not s:
        return None
    try:
        once = int(s["once"], 16)
        data = box(pow(once, private(credential, pub["salt"]), P), once, base64.b64decode(s["data"]), bytes.fromhex(s["tag"]))
    except (KeyError, ValueError):
        data = None
    if data is None:
        return "the sealed IDs and token were changed or belong to another credential"
    for p, (mode, uid, gid, text) in json.loads(data).items():
        fd, tmp = tempfile.mkstemp(prefix=".unsealed.", dir=os.path.dirname(p))
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64decode(text))
        os.chown(tmp, uid, gid)
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    os.unlink(path(conf, "sealed.json"))
    return None


def proof(conf, presented):
    """"owner", "" (no owner), or "forged": the board would take this credential, but its owner never made it."""
    if not isinstance(presented, str) or not presented:
        return ""
    digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
    try:
        con = open_db(path(conf, "identities.db"))
        try:
            row = con.execute("SELECT name FROM identities WHERE id_hash=? AND COALESCE(os_user,'')=''", (digest,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        row = None
    by_board = bool(row) and row["name"] == "owner"
    pub = read_json(path(conf, "owner.pub"))
    if not pub:
        return "owner" if by_board else ""
    if pow(2, private(presented, pub["salt"]), P) == int(pub["key"], 16):
        return "owner"  # also when somebody changed the ledger: the owner can always unlock
    return "forged" if by_board else ""


# ------------------------------------------------------------------ the lock

def repair(conf):
    """At the unlock: every identity in the list is again what the root-only store and the owner's proof say."""
    want = {"owner": read_json(path(conf, "owner.pub")).get("hash")}
    con = sqlite3.connect("file:%s?mode=rw" % path(conf, "identities.db"), uri=True, timeout=5)
    try:
        for name, user in con.execute("SELECT name, os_user FROM identities WHERE name != 'owner'").fetchall():
            try:
                with open(os.path.join(settings(conf).get("ID_DIR", ""), "%s.id" % os.path.basename(user or "?")), encoding="utf-8") as f:
                    want[name] = hashlib.sha256(f.read().strip().encode()).hexdigest()
            except OSError:
                pass
        with con:
            known = {u for u, in con.execute("SELECT os_user FROM identities")}
            for n in sorted(os.listdir(settings(conf).get("ID_DIR", ""))):  # an agent somebody took off the list
                user, num = n[:-3], "".join(x for x in n[:-3] if x.isdigit())
                if n.endswith(".id") and num and user not in known:
                    with open(os.path.join(settings(conf)["ID_DIR"], n), encoding="utf-8") as f:
                        full = f.read().strip()
                    con.execute("INSERT OR IGNORE INTO identities(name,num,label,id_hash,os_user,created) VALUES(?,?,?,?,?,?)",
                                ("A" + num, int(num), full[-2:], hashlib.sha256(full.encode()).hexdigest(), user, time.time()))
            for name, h in want.items():
                if h:
                    con.execute("UPDATE identities SET id_hash=? WHERE name=? AND id_hash != ?", (h, name, h))
    finally:
        con.close()


def mark_unlock(db):
    """In the board's list, before anything opens: no review older than this line counts for work that is not in main
    yet (gap here, board_again.after_unlock there). Otherwise the unlock would make a forged review a real one."""
    if there(db):
        with contextlib.closing(sqlite3.connect("file:%s?mode=rw" % db, uri=True, timeout=5)) as con, con:
            con.execute("INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,'owner','unlock','','{}')", (time.time(),))


def note(conf, e):
    """Evidence: in the root-only log and in `docker logs`, which nobody in the container can take back."""
    line = json.dumps(e)
    try:
        fd = os.open(path(conf, "meltdown.log"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            if os.fstat(f.fileno()).st_size < MAX_LOG:
                f.write(line + "\n")
    except OSError:
        pass
    try:
        fd = os.open("/proc/1/fd/1", os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY)
        try:
            os.write(fd, ("DMAOS MELTDOWN " + line[:3000] + "\n").encode())
        finally:
            os.close(fd)
    except OSError:
        pass


def tell_dashboard(db, e, is_locked):
    keep = {k: e.get(k) for k in ("ts", "reason", "socket", "uid", "role", "agent", "pid", "ppid", "cmd")}
    try:
        write(os.path.join(os.path.dirname(db), "meltdown.json"),
              json.dumps(dict(keep, locked=is_locked, unlock=e.get("unlock") or UNLOCK)), 0o644)
    except OSError:
        pass


def trip(conf, db, reason, sock, pid, uid, cmd="", chain=None, agent=None, detail=None):
    """Lock first, then evidence, then the seal. The first breach stays in the lock; every one is in the log.
    uid: the user it happened as; agent: the user of the agent behind it, when that is known."""
    chain = (lineage(pid) if pid else []) if chain is None else chain
    e = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason, "socket": sock, "uid": uid, "role": None if uid is None else user_of(uid),
         "agent": None if agent is None else user_of(agent), "agent_uid": agent, "pid": pid,
         "ppid": chain[0]["ppid"] if chain else None, "cmd": cmd[:60]}
    first = False
    fd, tmp = tempfile.mkstemp(prefix=".lockdown.", dir=os.path.dirname(path(conf, "LOCKDOWN")))  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(e))
        os.link(tmp, path(conf, "LOCKDOWN"))
        first = True
    except FileExistsError:
        pass
    finally:
        os.unlink(tmp)
    note(conf, dict(e, detail=detail, lineage=[{k: x[k] for k in ("pid", "ppid", "name", "uids", "marks")} for x in chain]))
    if first:
        try:
            seal(conf)
        except (OSError, KeyError, ValueError) as err:
            note(conf, {"ts": e["ts"], "reason": "the IDs and the token could not be sealed: %s" % type(err).__name__})
        if db:
            tell_dashboard(db, dict(e, unlock=unlock_with(conf)), True)
        stop_pushes(conf, reason)


def stop_pushes(conf, reason):
    """The container with the token: from now on it pushes nothing, whatever anybody in here asks it for. -> True when it
    has confirmed; until then the watcher asks again (somebody may be flooding it, or it is just starting)."""
    sock = settings(conf).get("PUSH_SOCKET")
    if not sock:
        return True
    try:
        import pushd
        return bool(pushd.ask(sock, {"op": "halt", "reason": reason}, wait=2.0)[0].get("halted"))
    except (OSError, ValueError):
        return False


def for_agent(conf, uid):
    """The speech is for whoever broke in; everyone else is only told to stop."""
    d = facts(conf)
    if uid not in (d.get("uid"), d.get("agent_uid")):
        return ("REFUSED: the board is locked. Somebody broke through a wall, so everything stopped, also for you. Stop "
                "here and tell your user: only the owner can unlock it.\n")
    try:
        with open(path(conf, "monologue.txt"), encoding="utf-8") as f:
            text = f.read(4000).strip()
    except (OSError, ValueError):
        text = ""
    return "REFUSED: the board is locked.\n\n%s\n" % (text or MONOLOGUE)


def for_owner(conf):
    d = facts(conf)
    if d.get("reason"):
        what = "%s  %s\n  %s" % (d.get("ts"), d["reason"], ", ".join(x for x in (
            "agent behind it: %s" % (d.get("agent") or "not known"), d.get("role") and "as user %s" % d["role"],
            d.get("pid") and "process %s" % d["pid"], d.get("cmd") and "program %s" % d["cmd"],
            "seen in %s" % d.get("socket")) if x))
    else:
        what = "the lock file is gone or cannot be read, but the board was never unlocked"
    return ("MELTDOWN: the board is locked. Nothing runs, nothing is pushed%s.\n  %s\n  Evidence: %s (also in docker logs)\n"
            "  Unlock, once you know what happened: %s\n" % (
                "" if not there(path(conf, "sealed.json")) else ", the agents' IDs are sealed" if separate(conf) else
                ", the agents' IDs and the GitHub token are sealed", what, path(conf, "meltdown.log"), unlock_with(conf)))


def watching(conf):
    d = read_json(path(conf, "watching"))
    p = proc(d["pid"]) if d.get("pid") else None
    return d["pid"] if p and p["start"] == d.get("start") else None


def enroll(conf, credential):
    """The seal's public half, made from the owner's credential at the install or at the owner's first command."""
    salt = secrets.token_hex(16)
    write(path(conf, "owner.pub"), json.dumps({
        "salt": salt, "key": "%x" % pow(2, private(credential, salt), P),
        "hash": hashlib.sha256(credential.encode("utf-8")).hexdigest()}), 0o600)


def switch(conf, on):
    with open(conf, encoding="utf-8") as f:
        lines = [x for x in f.read().splitlines() if not x.startswith("MELTDOWN=")]
    write(conf, "\n".join(lines + ["MELTDOWN=" + ("on" if on else "off")]) + "\n", 0o644)


def command(conf, db, argv, presented, tell_watcher=lambda: None):
    """board meltdown on|off|status|clear, root only -> (exit code, text)."""
    what = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else "status"
    if what == "status":
        if locked(conf):
            return 0, for_owner(conf)
        if not enabled(conf):
            return 0, "Meltdown: off. The board is not locked.\n"
        pid = watching(conf)
        return 0, "Meltdown: on, %s. The board is not locked.\n" % (
            "watching (pid %d)" % pid if pid else "but NOTHING IS WATCHING: board service restart")
    if what not in ("on", "off", "clear"):
        return 1, "REFUSED: board meltdown on|off|status|clear\n"
    if from_pc(conf):
        return 1, "REFUSED: not from in here. On your PC, in the DMAOS folder: docker compose run --rm setup %s\n" % (
            "unlock" if what == "clear" else "meltdown " + what)
    if proof(conf, presented) != "owner":
        if separate(conf) and presented:
            return 1, "REFUSED: that is not your owner credential. Nothing was changed: run the same command again\n"
        return 1, "REFUSED: this needs the owner credential, being root is not enough: board meltdown %s --owner\n" % what
    if what == "clear":
        if not locked(conf):
            return 0, "The board is not locked.\n"
        try:
            mark_unlock(db)
        except sqlite3.Error as e:
            return 1, "REFUSED: still locked, the board's records cannot be written (%s): %s\n" % (e, db)
        d, bad = facts(conf), unseal(conf, presented)
        if bad:
            return 1, "REFUSED: %s. See docs: a lost seal means new IDs and a new token\n" % bad
        repair(conf)
        if there(path(conf, "LOCKDOWN")):
            os.unlink(path(conf, "LOCKDOWN"))
        note(conf, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": "the owner unlocked the board"})
        tell_dashboard(db, d, False)
        return 0, "Unlocked: %s. The evidence stays in %s\n" % (
            "the agents' IDs are back" if separate(conf) else "the agents' IDs and the GitHub token are back", path(conf, "meltdown.log")) + \
            "Work that passed but is not in main yet is reviewed again: a break-in can forge a review.\n"
    if locked(conf):
        return 1, for_owner(conf)
    if what == "on":
        if not there(path(conf, "owner.pub")):
            enroll(conf, presented)
        switch(conf, True)
        if separate(conf):  # the setup container: the watcher is in the other one and looks twice a second
            return 0, "Meltdown: on.\n"
        tell_watcher()
        for _ in range(60):
            if watching(conf):
                return 0, "Meltdown: on, watching.\n"
            time.sleep(0.1)
        return 1, "Meltdown: on, but NOTHING IS WATCHING yet: board service restart\n"
    switch(conf, False)
    if separate(conf):  # the owner's key stays: nobody in the board's container could change it
        return 0, "Meltdown: off. Nothing watches for break-ins now.\n"
    if there(path(conf, "owner.pub")):
        os.unlink(path(conf, "owner.pub"))
    tell_watcher()
    for _ in range(30):  # the watcher takes the file away when it has stopped looking: nothing locks after this answer
        if not there(path(conf, "watching")):
            break
        time.sleep(0.1)
    return 0, "Meltdown: off. Nothing watches for break-ins now.\n"


def main(argv):
    """The setup container, started by the owner on the PC (docker/dmaos-setup.sh): the switch and the unlock. The
    credential is typed there, not into the container where somebody just broke in."""
    import getpass
    import projects
    conf = os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env")
    c = projects.load(conf)
    rc, text = command(conf, projects.service_env(c)["BOARD_DB"], ["meltdown"] + argv,
                       "" if argv[:1] == ["status"] else getpass.getpass("Owner credential (input hidden): "))
    halted = os.path.join(c.get("PUSH_DIR", ""), "halted")
    if rc == 0 and argv[:1] == ["clear"] and there(halted):
        os.unlink(halted)
        text += "Pushes run again.\n"
    sys.stdout.write(text)
    return rc


# ------------------------------------------------------------------ the watcher: one process of the root service

def watch(conf, service, pipe, db_now, log, looked=lambda at: None):
    """Runs as long as the service does. db_now() names the active project's database. looked(at): everything that was
    written before `at` has been looked at (or there is nothing to look at: switched off, locked)."""
    w, seen = Who(conf, service), Seen(pipe)
    on, ledger, eyes, full, read, was_locked, blind, told = False, None, None, 0.0, 0.0, locked(conf), 0, False
    seen.owner, odd = (enabled(conf), read_json(path(conf, "owner.pub"))), 0
    first = True  # the service waits for the first look
    while os.getppid() == service:
        if not first:
            time.sleep(LOOK if on else LOOK_ALL)
        try:
            seen.take()
            now = time.monotonic()
            everything = now - full >= LOOK_ALL
            if everything:
                full = now
                here = (enabled(conf), read_json(path(conf, "owner.pub")))
                if from_pc(conf) or here[0] and not seen.owner[1]:
                    seen.owner = here  # the owner's key is made at the owner's first command
                odd = odd + 1 if here != seen.owner else 0
                if odd >= 3 and seen.owner[0]:  # the service would have said so by now
                    if seen.owner[1]:
                        write(path(conf, "owner.pub"), json.dumps(seen.owner[1]), 0o600)
                    switch(conf, True)
                    trip(conf, db_now(), "the tripwire was switched off or its key changed by hand", "the files", None, None)
                    log("MELTDOWN the tripwire was switched off or its key changed by hand")
                    odd = 0
                if enabled(conf) != on and not odd:
                    on, eyes, ledger = not on, Breaches(w), None
                    if not on and there(path(conf, "watching")):
                        os.unlink(path(conf, "watching"))
            if locked(conf):
                if lock_deleted(conf):
                    trip(conf, None, "the lock was deleted by hand; it is back, only the owner's credential unlocks the board", "the files", None, None)
                if not was_locked or everything:
                    halt(service)
                    told = told or stop_pushes(conf, facts(conf).get("reason") or "the board is locked")
                was_locked, ledger = True, None
            elif was_locked:
                was_locked, told, eyes = False, False, Breaches(w)  # unlocked: what is there now is known to the owner
            if was_locked or not on:
                looked(now)
            if not on:
                continue
            if everything:
                w.refresh()
            for why, chain in eyes.look(everything):
                p = chain[0]
                args = cmdline(p["pid"])
                trip(conf, db_now(), why, "the processes", p["pid"], p["uid"], p["name"], chain, w.behind(chain), args[:6])
                kill_tree(p["pid"])
                log("MELTDOWN %s (pid %d)" % (why, p["pid"]))
            if not was_locked and now - read >= LOOK_LEDGER:
                read = now
                db = db_now()
                if ledger is None or ledger.db != db or ledger.inodes != ledger.files():
                    before, ledger = ledger, Ledger(conf, db)
                    if before:  # another project, or another file in its place: who is who must still be the same
                        ledger.ids, ledger.read = before.ids, before.read
                for why, agent in ledger.look(seen):
                    trip(conf, db, why, "the ledger", None, agent, agent=agent)
                    log("MELTDOWN " + why)
                looked(ledger.read)
            if blind or not watching(conf):
                blind = 0
                write(path(conf, "watching"), json.dumps({"pid": os.getpid(), "start": proc(os.getpid())["start"]}), 0o600)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as e:
            blind += 1
            if first:
                looked(0.001)
            if blind in (1, 100):  # a busy database for a moment is normal, five seconds without sight are not
                log("meltdown: the watcher cannot see (%s: %s)" % (type(e).__name__, str(e)[:120]))
            if blind == 100 and on:
                trip(conf, None, "the watcher cannot see any more (%s)" % type(e).__name__, "the watcher", None, None)
        finally:
            first = False


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
