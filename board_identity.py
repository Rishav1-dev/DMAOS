"""board_identity - identities issued by the board.  MIT License (see LICENSE).

An identity is a 20-character ID of letters and digits.
  * The first 18 characters are random: drawn here, one independent draw per character, from the operating system's
    secure random generator. They are never derived from another ID, a counter, a seed or the agent's number, and
    never chosen by an agent.
  * The last 2 characters are a label for humans: "A" plus the agent's number (A1 ... A9, then Aa, Ab ...), or "O9" for
    the owner. The label is never proof: the board checks the WHOLE 20-character string against a stored hash.
  * Only hashes are stored (SHA-256 of the full ID). Uniqueness of the random part is enforced across every ID ever
    issued. Regenerating an ID draws a completely new random part and stops the old ID working at once.
  * Failed checks are logged (never the string that was presented, only its 2-character ending and the OS user) and
    three failures from one OS user within ten minutes raise a flag to the owner.

Enforced identity (R6, BOARD_ID_DIR set by the setup script): an agent's ID is written to a root-only store and the
agent never sees, holds or types it. On every command the root board service learns the caller's OS user from the
kernel, picks that user's ID from the store and hands it to the board, which checks the hash AND the OS user.
Cooperative mode (no BOARD_ID_DIR): the ID goes to a file only that agent's OS user can read, and labels are trusted.
"""
import hashlib
import os
import secrets
import sqlite3
import string
import time

core = None  # the running board module, set by board_v3

ALPHABET = string.ascii_letters + string.digits  # 62 characters
RAND_LEN = 18
NUMBERS = "123456789abcdefghijklmnopqrstuvwxyz"  # up to 35 agent numbers
FAIL_WINDOW = 600
FAIL_LIMIT = 3


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def random_part():
    return "".join(secrets.choice(ALPHABET) for _ in range(RAND_LEN))


def migrate(con):
    con.executescript("""
CREATE TABLE IF NOT EXISTS identities(name TEXT PRIMARY KEY, num INTEGER, label TEXT NOT NULL,
    id_hash TEXT NOT NULL UNIQUE, os_user TEXT, created REAL, rotated REAL, rotations INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS issued(rand_hash TEXT PRIMARY KEY, name TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS auth_failures(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, os_user TEXT, label TEXT,
    cmd TEXT, reason TEXT);
""")


def _fresh_random_part(con, name):
    """A random part nobody has ever had; the database refuses duplicates."""
    for _ in range(50):
        rp = random_part()
        try:
            con.execute("INSERT INTO issued(rand_hash, name, ts) VALUES(?,?,?)", (sha(rp), name, time.time()))
            return rp
        except sqlite3.IntegrityError:
            continue
    raise RuntimeError("could not find a unique random part")


def _label(con, name, owner):
    if owner:
        return "O9", None
    row = con.execute("SELECT num FROM identities WHERE name=?", (name,)).fetchone()
    if row:
        return "A" + NUMBERS[row["num"] - 1], row["num"]
    n = con.execute("SELECT COALESCE(MAX(num),0) FROM identities").fetchone()[0] + 1
    if n > len(NUMBERS):
        raise core.Refuse("no more agent numbers: the label has room for %d agents" % len(NUMBERS))
    return "A" + NUMBERS[n - 1], n


def issue(con, name, os_user=None, owner=False, regen=False):
    """Create (or regenerate) an identity. Returns the full ID, to be shown once or written to a file; never stored."""
    with core.tx(con):
        label, num = _label(con, name, owner)
        full = _fresh_random_part(con, name) + label
        if regen:
            if not con.execute("SELECT 1 FROM identities WHERE name=?", (name,)).fetchone():
                raise core.Refuse("%s has no identity to regenerate" % name)
            con.execute("UPDATE identities SET id_hash=?, rotated=?, rotations=rotations+1 WHERE name=?",
                        (sha(full), time.time(), name))
        else:
            con.execute("INSERT INTO identities(name,num,label,id_hash,os_user,created) VALUES(?,?,?,?,?,?)",
                        (name, num, label, sha(full), os_user, time.time()))
    return full


def record_failure(con, os_user, label, cmd, reason):
    now = time.time()
    with core.tx(con):
        con.execute("INSERT INTO auth_failures(ts,os_user,label,cmd,reason) VALUES(?,?,?,?,?)",
                    (now, os_user or "", label, cmd, reason))
        n = con.execute("SELECT COUNT(*) FROM auth_failures WHERE ts>=? AND os_user=?",
                        (now - FAIL_WINDOW, os_user or "")).fetchone()[0]
        if n == FAIL_LIMIT:  # flag once, when the limit is crossed
            core.add_event(con, "board", "auth_flag", "", os_user=os_user or "?", count=n, window_min=FAIL_WINDOW // 60)


def verify(con, presented, os_user=None, cmd="", strict=False):
    """-> (name, None) or (None, reason). Only the whole string counts; the ending is just a label.
    strict (enforced identity, R6): the stored OS user must equal the presented one exactly, an empty side matches
    only an empty side. So the owner credential (stored without an OS user) works only from root, and an agent's ID
    works only from that agent's own OS user. Without strict an empty side skips the OS-user check (cooperative mode)."""
    shaped = (isinstance(presented, str) and len(presented) == RAND_LEN + 2 and presented.isascii()
              and presented.isalnum())
    label = presented[-2:] if isinstance(presented, str) and presented[-2:].isalnum() else "?"
    if shaped:
        row = con.execute("SELECT name, os_user FROM identities WHERE id_hash=?", (sha(presented),)).fetchone()
        if strict:
            ok = row and (row["os_user"] or "") == (os_user or "")
        else:
            ok = row and (row["os_user"] is None or os_user is None or row["os_user"] == os_user)
        if ok:
            return row["name"], None
        reason = "unknown ID" if not row else "ID presented from the wrong OS user"
    else:
        reason = "malformed ID"
    record_failure(con, os_user, label, cmd, reason)
    return None, reason


def write_secret(path, text, uid=None, gid=None):
    """Write a secret file that only its owner can read."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, mode=0o700, exist_ok=True)
    # A fresh, unpredictable temp name created exclusively (mkstemp uses O_EXCL), and ownership/mode set
    # on the open descriptor, so a link planted in the folder can never redirect the write or the chown.
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w") as f:
            if uid is not None:
                os.fchown(f.fileno(), uid, gid)
            os.fchmod(f.fileno(), 0o600)
            f.write(text + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _enroll(con, name, user, file):
    full = issue(con, name, os_user=user)
    _deliver(name, user, file, full)


def _deliver(name, user, file, full):
    id_dir = os.environ.get("BOARD_ID_DIR")  # enforced identity: a root-only store, the agent never sees its ID
    if file:
        write_secret(file, full)
        where = file
    elif id_dir:
        where = os.path.join(id_dir, "%s.id" % user)
        write_secret(where, full, 0, 0)
    else:
        import pwd
        pw = pwd.getpwnam(user)
        where = os.path.join(pw.pw_dir, ".board-id")
        write_secret(where, full, pw.pw_uid, pw.pw_gid)
    print("%s: ID written to %s (%s; not shown here)" % (
        name, where, "readable only by root; the agent never sees it" if id_dir and not file else "readable only by that user"))


def _show_owner(full):
    print("OWNER CREDENTIAL (shown once; keep it in your password manager; it is stored nowhere readable):")
    print("  " + full)


def cmd_admin(con, a, me):
    """The owner's offline tool. Runs as root, from the Docker Desktop Exec tab. Never reachable by agents."""
    if os.geteuid() != 0:
        raise core.Refuse("admin commands run as root, from the owner's Docker Desktop Exec tab")
    act = a.action
    if act == "list":
        rows = con.execute("SELECT name,label,os_user,created,rotations FROM identities ORDER BY num IS NULL, num").fetchall()
        print("%-10s %-5s %-12s %-18s %s" % ("name", "label", "os user", "created", "regenerated"))
        for r in rows:
            print("%-10s %-5s %-12s %-18s %d" % (r["name"], r["label"], r["os_user"] or "-", core.clock(r["created"]), r["rotations"]))
        if not rows:
            print("(no identities yet: board admin init --agents agent1:A1,agent2:A2)")
    elif act == "failures":
        rows = con.execute("SELECT ts,os_user,label,cmd,reason FROM auth_failures WHERE ts>=? ORDER BY id DESC LIMIT 30",
                           (time.time() - (a.since or 1440) * 60,)).fetchall()
        for r in rows:
            print("%s  os user %-10s ending %-3s %-10s %s" % (core.clock(r["ts"]), r["os_user"] or "-", r["label"], r["cmd"] or "-", r["reason"]))
        if not rows:
            print("No failed ID checks in that period.")
    elif act == "init":
        if not con.execute("SELECT 1 FROM identities WHERE name='owner'").fetchone():
            _show_owner(issue(con, "owner", owner=True))
        else:
            print("owner: already has a credential (board admin regen owner issues a new one)")
        for pair in [x for x in (a.agents or "").split(",") if x.strip()]:
            user, _, name = pair.partition(":")
            name = core.norm_id(name or user)
            if con.execute("SELECT 1 FROM identities WHERE name=?", (name,)).fetchone():
                print("%s: already enrolled (board admin regen %s replaces its ID)" % (name, name))
            else:
                _enroll(con, name, user.strip(), None)
    elif act == "enroll":
        if not a.name or not (a.user or a.file):
            raise core.Refuse("usage: board admin enroll NAME --user OSUSER   (tests: --file PATH)")
        _enroll(con, core.norm_id(a.name), a.user, a.file)
    elif act == "regen":
        if not a.name:
            raise core.Refuse("usage: board admin regen NAME   (owner: board admin regen owner)")
        name = "owner" if a.name.lower() == "owner" else core.norm_id(a.name)
        full = issue(con, name, owner=(name == "owner"), regen=True)
        if name == "owner":
            _show_owner(full)
        else:
            row = con.execute("SELECT os_user FROM identities WHERE name=?", (name,)).fetchone()
            _deliver(name, row["os_user"], a.file, full)
        print("The old ID for %s stopped working immediately." % name)
    elif act == "reset-board":
        if not a.yes:
            raise core.Refuse("this clears every task, event, lock, diff and usage row (identities stay). Add --yes. "
                              "A backup copy is made first.")
        import shutil
        bdir = os.path.join(os.path.dirname(core.DB_PATH), "backup")
        os.makedirs(bdir, exist_ok=True)
        dest = os.path.join(bdir, "board-before-reset-%d.db" % int(time.time()))
        shutil.copy(core.DB_PATH, dest)
        import sys
        plan = sys.modules.get("board_plan")
        with core.tx(con):
            kept = plan.keep_history(con) if plan and plan.core else 0  # the next board's estimates start from it
            for t in ("tasks", "events", "locks", "usage", "diffs", "snapshots", "checks", "check_runs", "failures",
                      "failed_code"):
                try:
                    con.execute("DELETE FROM %s" % t)
                except sqlite3.OperationalError:
                    pass
        print("Board reset. Backup: %s" % dest)
        if kept:
            print("Kept the speed of %d finished tasks: the next estimates start from it." % kept)


def cmd_whoami(con, a, me):
    base = me.split(".")[0] if me else None
    row = con.execute("SELECT label, os_user FROM identities WHERE name=?", (base,)).fetchone() if me else None
    if os.environ.get("BOARD_HARDENED") == "1":
        if not me:
            print("No identity: you called as root without --as owner (read-only commands only).")
        else:
            print("%s%s. Verified: the OS user comes from the kernel and your 20-character ID matched it."
                  % (me, (" (label %s, OS user %s)" % (row["label"], row["os_user"] or "root")) if row else ""))
        return
    if not me:
        print("No identity. Say who you are with --as NAME (the board will issue IDs in the enforced-identity step).")
    else:
        print("%s%s. Identity is by label until the enforced-identity step; the board will then verify a 20-character ID."
              % (me, (" (label %s, OS user %s)" % (row["label"], row["os_user"] or "-")) if row else ""))
