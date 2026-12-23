#!/usr/bin/env python3
"""projects - several projects, one active at a time.  MIT License (see LICENSE).

The registry (root side): every project's paths and which one is active. The root service asks it per request; the
owner's `board project add|switch|list` run it as root (the CLI part of this file). Standard library only.

  /etc/dmaos/projects/<NAME>/project.env   PROJECT, BOARD_DB, BOARD_OUT, GIT_DIR, GIT_CONF_DIR, RUNS_DIR, HELD_DIR
  /etc/dmaos/active                         the active project's name
(with compose: STATE_DIR in board.env instead of /etc/dmaos, and the tokens in a container of their own, pushd.py)
Today's board becomes the default project in place (its paths do not move).
"""
import os
import re
import sys

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
KEYS = ("PROJECT", "BOARD_DB", "BOARD_OUT", "GIT_DIR", "GIT_CONF_DIR", "RUNS_DIR", "HELD_DIR")


class ProjectError(Exception):
    """User-facing."""


def read_env(path):
    c = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                c[k.strip()] = v.strip().strip('"')
    return c


def load(conf_path):
    c = read_env(conf_path)
    c["IDENTITIES"] = os.path.join(c.get("STATE_DIR") or os.path.dirname(os.path.abspath(conf_path)), "identities.db")
    c.setdefault("PROJECTS_CONF", "/etc/dmaos/projects")
    c.setdefault("ACTIVE_FILE", "/etc/dmaos/active")
    c.setdefault("PROJECTS_DATA", "/var/lib/board/projects")
    c.setdefault("PROJECTS_GIT", "/var/lib/dmaos/projects")
    c.setdefault("SWITCH_MARK", os.path.join(c.get("RUN_DIR", "/run/dmaos"), "switching"))
    c.setdefault("SWITCH_NOTICE", "/var/lib/board/switch-notice.json")
    # the same users as the service (boardd), so a board.env from an older install never means "run as root"; an explicit
    # empty value (tests) is kept
    for k, v in (("GIT_USER", "gitsvc"), ("SYNC_USER", "gitsync"), ("SANDBOX_USER", "sandbox"),
                 ("SERVICE_USER", "boardsvc"), ("PROJECT_GROUP", "dmaos")):
        c.setdefault(k, v)
    return c


def identities(c):
    """The path of the one list of who is who (board_identity.py), the same for every project; made here at first use."""
    import pwd
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import board_identity
    db = project(c, active(c))["BOARD_DB"] if os.path.isfile(c["ACTIVE_FILE"]) else c["BOARD_DB"]
    board_identity.share(c["IDENTITIES"], db, pwd.getpwnam(c["SERVICE_USER"] or "root").pw_gid)
    return c["IDENTITIES"]


def valid(name):
    return bool(NAME_RE.match(name or ""))


def default_name(c):
    n = re.sub(r"[^a-z0-9-]+", "-", os.path.basename(c["PROJECT"].rstrip("/")).lower()).strip("-")[:40]
    return n if valid(n) else "project"


def conf_file(c, name):
    return os.path.join(c["PROJECTS_CONF"], name, "project.env")


def write_atomic(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def register(c, name, paths):
    if not valid(name):
        raise ProjectError("project names are lowercase letters, digits and -, up to 40 (not %r)" % name)
    text = "# a DMAOS project; paths only, no secrets\n" + "".join("%s=%s\n" % (k, paths[k]) for k in KEYS)
    write_atomic(conf_file(c, name), text)


def migrate(c):
    """Today's board becomes the default project, once. -> its name."""
    act = c["ACTIVE_FILE"]
    if os.path.isfile(act):
        return open(act, encoding="utf-8").read().strip()
    name = default_name(c)
    if not os.path.isfile(conf_file(c, name)):
        register(c, name, {"PROJECT": c["PROJECT"], "BOARD_DB": c["BOARD_DB"], "BOARD_OUT": c["BOARD_OUT"],
                           "GIT_DIR": c.get("GIT_DIR", "/var/lib/dmaos/git/repo"),
                           "GIT_CONF_DIR": c.get("GIT_CONF_DIR", "/etc/dmaos/git"),
                           "RUNS_DIR": c.get("RUNS_DIR", "/var/lib/dmaos/runs"),
                           "HELD_DIR": c.get("HELD_DIR", "/var/lib/dmaos/held")})
    write_atomic(act, name + "\n")
    return name


def names(c):
    d = c["PROJECTS_CONF"]
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if valid(n) and os.path.isfile(conf_file(c, n)))


def active(c):
    if not os.path.isfile(c["ACTIVE_FILE"]):
        return migrate(c)
    return open(c["ACTIVE_FILE"], encoding="utf-8").read().strip()


def project(c, name):
    if not valid(name) or not os.path.isfile(conf_file(c, name)):
        raise ProjectError("unknown project %s (board project list)" % name)
    p = read_env(conf_file(c, name))
    for k in KEYS:
        if not os.path.isabs(p.get(k, "")):
            raise ProjectError("project %s: %s is not an absolute path" % (name, k))
    p["NAME"] = name
    return p


def new_paths(c, name):
    ws = os.path.dirname(c["PROJECT"].rstrip("/"))
    git = os.path.join(c["PROJECTS_GIT"], name)
    data = os.path.join(c["PROJECTS_DATA"], name)
    return {"PROJECT": os.path.join(ws, name), "BOARD_DB": os.path.join(data, "board.db"),
            "BOARD_OUT": os.path.join(data, "out"), "GIT_DIR": os.path.join(git, "git", "repo"),
            "GIT_CONF_DIR": os.path.join(c["PROJECTS_CONF"], name, "git"),
            "RUNS_DIR": os.path.join(git, "runs"), "HELD_DIR": os.path.join(git, "held")}


def service_env(c):
    """The service config with the active project's paths over it."""
    name = active(c)
    out = dict(c)
    out.update({k: v for k, v in project(c, name).items() if k in KEYS})
    out["PROJECT_NAME"] = name
    return out


# ================================================================== the owner's commands (root, Exec tab)

REFUSAL = "owner command: run it as root in the Docker Desktop Exec tab"
HINT = "use board help --owner / board help --agent to view board commands"  # = board_help.HINT
HERE = os.path.dirname(os.path.abspath(__file__))


def say(yes, text):
    print(("  DO:   " if yes else "  PLAN: ") + text)


def git_url(p):
    try:
        return read_env(os.path.join(p["GIT_CONF_DIR"], "settings")).get("URL", "")
    except OSError:
        return ""


def ro(db):
    import sqlite3
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    con.row_factory = sqlite3.Row
    return con


def progress(p):
    if not os.path.isfile(p["BOARD_DB"]):
        return "no board yet"
    try:
        con = ro(p["BOARD_DB"])
        mods = {}
        for r in con.execute("SELECT COALESCE(module, id) AS m, status FROM tasks WHERE status != 'proposed'"):
            mods.setdefault(r["m"], []).append(r["status"])
        con.close()
    except Exception:  # noqa: BLE001  a board without tables yet, or busy: never break the list
        return "progress unknown"
    done = sum(1 for s in mods.values() if all(x == "done" for x in s))
    busy = sum(1 for s in mods.values() if any(x in ("claimed", "review", "testing", "passed") for x in s))
    return "%d of %d modules done, %d in progress" % (done, len(mods), busy)


def paused_since(p):
    try:
        con = ro(p["BOARD_DB"])
        r = con.execute("SELECT value FROM settings WHERE key='paused_at'").fetchone()
        con.close()
    except Exception:  # noqa: BLE001
        return ""
    import time
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(r["value"]))) if r else ""


def cmd_list(c, a):
    act = active(c)
    for n in names(c):
        p = project(c, n)
        since = paused_since(p)
        state = "ACTIVE" if n == act else ("paused since %s" % since if since else "paused")
        print("%s  %s  %s  %s  %s" % (n, state, p["PROJECT"], git_url(p) or "-", progress(p)))
    return 0


def cmd_env(c, a):
    p = project(c, active(c))
    for k in KEYS:
        print("%s=%s" % (k, p[k]))
    print("PROJECT_NAME=%s" % p["NAME"])
    return 0


def board_admin(c, p, args):
    """board.py as root on one project's database (like the client's run_admin), giving it back to the service."""
    import subprocess
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "HOME": "/root",
           "BOARD_DB": p["BOARD_DB"], "BOARD_ROOT": p["PROJECT"], "BOARD_OUT": p["BOARD_OUT"],
           "BOARD_IDENTITIES": identities(c), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, os.path.join(c["CODE"], "board.py")] + args, env=env, capture_output=True,
                       text=True)
    svc = c.get("SERVICE_USER", "boardsvc")
    subprocess.run(["chown", "-R", "%s:%s" % (svc, svc) if svc != "root" else "root",
                    os.path.dirname(p["BOARD_DB"])], stderr=subprocess.DEVNULL)
    if r.returncode:
        raise ProjectError("board %s failed: %s" % (" ".join(args[:2]), (r.stdout + r.stderr).strip()[-300:]))
    return r.stdout


def user_ids(c, key, default):
    import pwd
    name = c.get(key, default)
    if not name:
        return None
    p = pwd.getpwnam(name)
    return p.pw_uid, p.pw_gid


def as_group(path, *cmd):
    """Runs chmod as the folder's own group: the container has no CAP_FSETID, so from root alone every chmod silently takes
    away the setgid bit, and then a new file of one agent no longer belongs to all of them."""
    import subprocess
    me = ["setpriv", "--regid", str(os.stat(path).st_gid), "--clear-groups", "--"] if os.geteuid() == 0 else []
    subprocess.run(me + list(cmd), check=True)


def set_group_write(path, on):
    as_group(path, "chmod", "-R", "g+w" if on else "g-w", path)
    as_group(path, "find", path, "-type", "d", "-exec", "chmod", "g+s", "{}", "+")  # also what lost it before


def here_only(c, words):
    """With compose the token is typed in the setup container, never in the board's (there this folder is empty)."""
    if c.get("PUSH_SOCKET") and not os.path.isdir(os.path.join(c.get("PUSH_DIR", ""), "projects")):
        raise ProjectError("not from in here, the token never comes into this container. On your PC, in the DMAOS "
                           "folder: docker compose run --rm setup %s" % words)


def far_conf(c, name):
    """What gitops needs to ask the token's container about this project."""
    return dict(c, PUSH_NAME=name, **{k: v for k, v in project(c, name).items() if k in KEYS})


def cmd_save_token(c, a):
    """setup.sh, in the setup container: the active project's address and, on stdin, its token (empty: keep it)."""
    import pushd
    pushd.save(c["PUSH_DIR"], active(c), a.name, sys.stdin.read().strip(), (user_ids(c, "GIT_USER", "gitsvc") or [None])[0])
    return 0


def cmd_first_copy(c, a):
    import gitops
    try:
        gitops.first_copy(far_conf(c, active(c)))
    except gitops.GitopsError as e:
        raise ProjectError(str(e))
    return 0


def ask(how, question):
    try:
        return how(question).strip()
    except (KeyboardInterrupt, EOFError):
        raise ProjectError("stopped: nothing was added")


def cmd_add(c, a):
    import shutil
    import subprocess
    sys.path.insert(0, HERE)
    import gitops
    name, yes = a.name, a.yes
    if yes:
        here_only(c, "project " + name)
    if not valid(name):
        raise ProjectError("project names are lowercase letters, digits and -, up to 40 (not %r)" % name)
    active(c)  # migrates today's board first, so it is never lost
    if name in names(c):
        raise ProjectError("project %s already exists (board project list --owner)" % name)
    np = new_paths(c, name)
    if os.path.exists(np["PROJECT"]):
        raise ProjectError("the folder %s already exists: pick another name" % np["PROJECT"])
    url = a.url
    cur = project(c, active(c))
    s = read_env(os.path.join(cur["GIT_CONF_DIR"], "settings")) if os.path.isfile(
        os.path.join(cur["GIT_CONF_DIR"], "settings")) else {}
    gname, gmail = a.git_name or s.get("NAME", ""), a.git_email or s.get("EMAIL", "")
    if yes and not url:
        url = ask(input, "  Repository URL (https://github.com/OWNER/REPO.git): ")
    if yes and c.get("PUSH_SOCKET") and not url.startswith("https://"):
        raise ProjectError("the repository URL must start with https://")
    print("New project %s:" % name)
    say(yes, "clone %s into the board's copy %s (as gitsvc, with this project's own token)" % (url or "<URL>", np["GIT_DIR"]))
    say(yes, "clone the board's copy into %s (origin = the repository); read-only until you switch to it" % np["PROJECT"])
    say(yes, "a fresh board %s (planning phase); the agents and the owner are the same in every project" % np["BOARD_DB"])
    if not yes:
        print("Add --owner to do it (it asks for the token, hidden).")
        return 0
    if not url:
        raise ProjectError("a repository URL is needed")
    tok_file = os.environ.get("DMAOS_TOKEN_FILE")
    if tok_file:
        token = open(tok_file, encoding="utf-8").read().strip()
    else:
        import getpass
        token = ask(getpass.getpass, "  Push token for %s (hidden; this repository only, Contents: read and write): " % url)
    if not token:
        raise ProjectError("a push token is needed: nothing was added")
    if not gname or not gmail:
        gname = gname or ask(input, "  Your git name: ")
        gmail = gmail or ask(input, "  Your git email: ")
    made = [os.path.join(c["PROJECTS_CONF"], name), np["PROJECT"], os.path.dirname(os.path.dirname(np["GIT_DIR"])),
            os.path.dirname(np["BOARD_DB"])]
    try:
        add_steps(c, name, np, cur, url, token, gname, gmail, gitops)
    except BaseException as e:  # a typo in the URL or a bad token must not leave half a project behind
        if c.get("PUSH_SOCKET"):
            made.append(os.path.join(c["PUSH_DIR"], "projects", name))
        for d in made:
            shutil.rmtree(d, ignore_errors=True)
        raise ProjectError("nothing was added (%s)" % str(e).strip().splitlines()[-1][:300] if str(e).strip() else
                           "nothing was added")
    print("ADDED %s. Switch to it: board project switch %s --owner" % (name, name))
    return 0


def add_steps(c, name, np, cur, url, token, gname, gmail, gitops):
    import shutil
    import subprocess
    gitu = user_ids(c, "GIT_USER", "gitsvc")
    # git settings and token: this project's own
    os.makedirs(np["GIT_CONF_DIR"], 0o750, exist_ok=True)
    write_atomic(os.path.join(np["GIT_CONF_DIR"], "settings"),
                 "# no secrets here (the token is in ./token)\nURL=%s\nNAME=%s\nEMAIL=%s\nBRANCH=main\n" % (url, gname, gmail))
    if c.get("PUSH_SOCKET"):
        import pushd
        pushd.save(c["PUSH_DIR"], name, url, token, gitu and gitu[0])
    else:
        write_atomic(os.path.join(np["GIT_CONF_DIR"], "token"), token + "\n", 0o600)
    shutil.copy(os.path.join(HERE, "askpass.sh"), os.path.join(np["GIT_CONF_DIR"], "askpass.sh"))
    os.chmod(os.path.join(np["GIT_CONF_DIR"], "askpass.sh"), 0o750)
    for d, mode in ((os.path.dirname(np["GIT_DIR"]), 0o700), (np["RUNS_DIR"], 0o711), (np["HELD_DIR"], 0o700)):
        os.makedirs(d, mode, exist_ok=True)
        os.chmod(d, mode)
    os.chmod(os.path.dirname(os.path.dirname(np["GIT_DIR"])), 0o711)
    if gitu:
        if not c.get("PUSH_SOCKET"):
            os.chown(os.path.join(np["GIT_CONF_DIR"], "token"), gitu[0], gitu[1])
        os.chown(np["GIT_CONF_DIR"], 0, gitu[1])
        os.chown(os.path.join(np["GIT_CONF_DIR"], "askpass.sh"), 0, gitu[1])
        os.chown(os.path.dirname(np["GIT_DIR"]), gitu[0], gitu[1])
    gc = dict(c, **{k: np[k] for k in KEYS})
    if c.get("PUSH_SOCKET"):
        gitops.first_copy(dict(gc, PUSH_NAME=name))
    else:
        gitops.run(gc, "GIT_USER", gitops.GIT + ["clone", "-q", url, np["GIT_DIR"]], cwd="/", env=gitops.auth_env(gc))
    # the shared folder: a local clone of the board's copy, origin pointing at the repository
    # git refuses to read another user's repository unless a config FILE allows it (its helper drops -c): only this one
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".gitconfig") as f:
        f.write("[safe]\n\tdirectory = %s\n\tdirectory = %s/.git\n" % (np["GIT_DIR"], np["GIT_DIR"]))
        f.flush()
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "clone", "-q", np["GIT_DIR"], np["PROJECT"]], check=True,
                       capture_output=True, env=dict(os.environ, GIT_CONFIG_GLOBAL=f.name))
    subprocess.run(["git", "-C", np["PROJECT"], "remote", "set-url", "origin", url], check=True)
    pg = c.get("PROJECT_GROUP", "dmaos")
    subprocess.run(["chgrp", "-R", pg, np["PROJECT"]], check=True)
    as_group(np["PROJECT"], "chmod", "-R", "g+rX,o-rwx", np["PROJECT"])  # sandbox (checks) must not read it
    set_group_write(np["PROJECT"], False)  # frozen until switched to
    # its board: fresh tables. Who is who stands in the one list of all projects
    os.makedirs(os.path.dirname(np["BOARD_DB"]), 0o700, exist_ok=True)
    os.makedirs(np["BOARD_OUT"], 0o755, exist_ok=True)
    board_admin(c, np, ["admin", "list"])
    register(c, name, np)


def busy_commands(c):
    """Agents with a board command running right now (the switch waits for them)."""
    code = os.path.join(c.get("CODE", "/opt/dmaos"), "board.py")
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            argv = open("/proc/%s/cmdline" % pid, "rb").read().split(b"\0")
            if code.encode() not in argv or b"serve" in argv:
                continue
        except OSError:
            continue
        try:
            env = open("/proc/%s/environ" % pid, "rb").read().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue  # the command ended meanwhile
        except OSError:
            out.append("an agent (process %s)" % pid)  # fail closed: if in doubt it is busy
            continue
        who = [e[len(b"BOARD_PEER_USER="):].decode() for e in env if e.startswith(b"BOARD_PEER_USER=")]
        if who and who[0] != "root":
            out.append(who[0])
    return sorted(set(out))


def cmd_switch(c, a):
    import json
    import time
    name, yes = a.name, a.yes
    new = project(c, name)
    cur_name = active(c)
    mark = c["SWITCH_MARK"]
    crashed = os.path.exists(mark)
    if name == cur_name and not crashed:
        print("%s is already active" % name)
        return 0
    old = project(c, cur_name)
    print("Switch from %s to %s:" % (cur_name, name))
    say(yes, "hold every board command; wait up to 60 s for running ones to finish")
    if name != cur_name:
        say(yes, "pause %s (its clock stops) and make %s read-only" % (cur_name, old["PROJECT"]))
    say(yes, "resume %s (timers move forward by its paused time) and make %s writable" % (name, new["PROJECT"]))
    say(yes, "agents are told on their next board command; board wait hands them the work")
    if not yes:
        print("Add --owner to do it.")
        return 0
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    open(mark, "w").close()
    try:
        t0 = time.time()
        busy = busy_commands(c)
        while busy and time.time() - t0 < float(os.environ.get("DMAOS_SWITCH_WAIT", "60")):
            time.sleep(1)
            busy = busy_commands(c)
        if busy:
            print("REFUSED: still running a board command after 60 s: %s. Nothing was switched; try again." % ", ".join(busy))
            return 1
        paused_old = False
        try:
            if name != cur_name:
                out = board_admin(c, old, ["admin", "pause", "--to", name]).strip().splitlines()
                paused_old = True
                held = json.loads(out[-1]) if out else {}
                set_group_write(old["PROJECT"], False)
            board_admin(c, new, ["admin", "resume"])
            set_group_write(new["PROJECT"], True)
            if name != cur_name:
                write_atomic(c["SWITCH_NOTICE"], json.dumps({"from": cur_name, "to": name, "at": time.time(),
                                                             "held": held}))
            write_atomic(c["ACTIVE_FILE"], name + "\n")
        except Exception as e:  # noqa: BLE001  undo: the old project goes on as it was
            if paused_old:
                set_group_write(old["PROJECT"], True)
                try:
                    board_admin(c, old, ["admin", "resume"])
                except ProjectError:
                    pass
            raise ProjectError("the switch to %s failed and was undone; %s is still active (%s)" % (
                name, cur_name, str(e).strip()[:300]))
        if not os.environ.get("DMAOS_NO_DASHBOARD"):
            import subprocess
            subprocess.run(["sh", os.path.join(c["CODE"], "setup", "setup.sh"), "dashboard-restart", "--yes"])
    finally:
        os.unlink(mark) if os.path.exists(mark) else None
    print("ACTIVE: %s%s. Agents are told on their next board command." % (
        name, (" (paused: %s)" % cur_name) if name != cur_name else " (switch finished)"))
    return 0


def main(argv=None):
    import argparse

    class HintParser(argparse.ArgumentParser):  # a wrong command: one plain line and the hint (= board_help.wrong_command)
        def error(self, message):
            m = re.match(r"argument (\S+): invalid choice: '?([^'\s,]*)", message)
            line = ("%s: invalid %s: %s" % (self.prog, "command" if m.group(1) == "cmd" else "choice", m.group(2))
                    if m else "%s: error: %s" % (self.prog, message))
            sys.stderr.write(line + "\n" + HINT + "\n")
            self.exit(2)

    ap = HintParser(prog="board project")
    ap.add_argument("--conf", default=os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("env")
    sub.add_parser("first-copy")  # these two: setup.sh in the setup container
    sub.add_parser("save-token").add_argument("name", metavar="URL")
    s = sub.add_parser("add")
    s.add_argument("name")
    s.add_argument("--url", default="")
    s.add_argument("--git-name", dest="git_name", default="")
    s.add_argument("--git-email", dest="git_email", default="")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("switch")
    s.add_argument("name")
    s.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    if os.geteuid() != 0:
        print(REFUSAL)
        return 1
    c = load(a.conf)
    try:
        return {"list": cmd_list, "env": cmd_env, "add": cmd_add, "switch": cmd_switch, "first-copy": cmd_first_copy,
                "save-token": cmd_save_token}[a.cmd](c, a)
    except Exception as e:  # noqa: BLE001  the owner gets one plain line, never a traceback
        print("REFUSED: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
