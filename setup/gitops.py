"""gitops - the board's file and git work for R7.  MIT License (see LICENSE).

Run by the root service (boardd) on its git socket; the tests import it directly. Standard library only.

Safety rules kept everywhere here:
  * files are read from the shared (agent-writable) project only as regular files: no symlinks, no `..`, nothing
    inside .git, nothing secret-looking; a refusal names the file;
  * git runs only in the board's own copy (and, for the pointer move, in the shared folder as an agent-level user),
    always with hooks off and no credential helper; the token is read only by askpass.sh as GIT_USER and never
    appears on a command line, in an error, a log or the output.
"""
import contextlib
import fnmatch
import grp
import hashlib
import io
import json
import os
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import tarfile

PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# The same list as board_extra.SENSITIVE (tests/test_r7.sh checks they match).
SENSITIVE = (".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*",
             "*secret*", "*credentials*", "*.keystore")
SENSITIVE_PATHS = [".githooks/", ".github/", ".gitattributes", ".gitmodules", "Dockerfile*", "*.sh", "*.ps1",
                   "Makefile", "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
                   "Pipfile.lock", "requirements*.txt", "Cargo.lock", "go.sum"]
GIT = ["git", "--literal-pathspecs", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", "-c", "core.fsmonitor=false",
       "-c", "commit.gpgsign=false", "-c", "protocol.file.allow=always",
       # Git tidies up by itself now and then. Not in the background: there the tripwire cannot see who starts it.
       "-c", "gc.autoDetach=false", "-c", "maintenance.autoDetach=false"]
PATTERN_RE = re.compile(r"[*?\[\]:]|^!")  # characters git would read as a pathspec pattern or magic
KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,39}$")
RUN_RE = re.compile(r"^[0-9a-f]{16}$")
TOKEN_RE = re.compile(r"(gh[pousr]_|github_pat_)[A-Za-z0-9_]+")


class GitopsError(Exception):
    """User-facing; never holds the token."""


def load(path):
    c = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                c[k.strip()] = v.strip().strip('"')
    for k in ("PROJECT", "GIT_DIR", "GIT_CONF_DIR", "RUNS_DIR", "HELD_DIR"):
        if not c.get(k):
            raise GitopsError("%s missing in %s" % (k, path))
    return c


def config(c):
    path = c.get("BOARD_CONFIG") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                 "board.config.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ users and processes

GUARD = None  # set by boardd.py while the tripwire is on


def ids(c, key):
    """(uid, gid, groups) to run as for a conf user key, or None: run as the current user (tests, not root)."""
    name = c.get(key, "")
    if not name or os.geteuid() != 0:
        return None
    p = pwd.getpwnam(name)
    groups = [g.gr_gid for g in grp.getgrall() if name in g.gr_mem]
    return p.pw_uid, p.pw_gid, groups


def run(c, key, argv, cwd=None, env=None, data=None, check=True):
    e = {"PATH": PATH, "LANG": "C.UTF-8", "HOME": "/nonexistent", "GIT_TERMINAL_PROMPT": "0",
         "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    e.update(env or {})
    kw = {}
    who = ids(c, key)
    if who:
        kw = {"user": who[0], "group": who[1], "extra_groups": who[2]}
        held = GUARD(who) if GUARD else None  # the tripwire: git starts only its own helpers (execguard.py)
        if held:
            argv = [shutil.which(argv[0], path=PATH) or argv[0]] + argv[1:]
            kw["preexec_fn"] = held.lock
    p = subprocess.run(argv, cwd=cwd, env=e, input=data, capture_output=True, close_fds=True, **kw)
    if check and p.returncode:
        raise GitopsError(redact(c, (p.stderr or p.stdout).decode("utf-8", "replace").strip()) or
                          "%s failed (exit %d)" % (argv[min(len(argv) - 1, len(GIT))], p.returncode))
    return p


def redact(c, text):
    text = TOKEN_RE.sub("***", text)
    text = re.sub(r"(https?://)[^/@\s]+@", r"\1***@", text)
    try:
        with open(os.path.join(c["GIT_CONF_DIR"], "token"), encoding="utf-8") as f:
            tok = f.read().strip()
        if tok:
            text = text.replace(tok, "***")
    except OSError:
        pass
    return text


def chown_tree(c, path, key, skip_git=False):
    who = ids(c, key)
    if not who:
        return
    for root, dirs, files in os.walk(path):
        if skip_git:
            dirs[:] = [d for d in dirs if d != ".git"]
        for n in [root] + [os.path.join(root, x) for x in dirs + files]:
            os.lchown(n, who[0], who[1])


def git(c, *args, check=True, cwd=None, env=None, data=None):
    return run(c, "GIT_USER", GIT + list(args), cwd=cwd or c["GIT_DIR"], env=env, data=data, check=check)


def tip(c, branch=None):
    """The board copy's view of main on GitHub (origin/<branch>), or "" if there is none yet."""
    branch = branch or settings(c).get("BRANCH", "main")
    p = git(c, "rev-parse", "-q", "--verify", "refs/remotes/origin/%s^{commit}" % branch, check=False)
    return p.stdout.decode().strip() if p.returncode == 0 else ""


def settings(c):
    s = {}
    try:
        with open(os.path.join(c["GIT_CONF_DIR"], "settings"), encoding="utf-8") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k and not k.startswith("#"):
                    s[k.strip()] = v.strip()
    except OSError:
        pass
    s.setdefault("BRANCH", "main")
    return s


# ------------------------------------------------------------------ safe paths

def clean(rel):
    r = (rel or "").replace("\\", "/").strip()
    while r.startswith("./"):
        r = r[2:]
    r = r.rstrip("/")
    parts = r.split("/")
    if not r or r.startswith("/") or ".." in parts or "" in parts:
        raise GitopsError("%s is outside the project" % rel)
    if ".git" in parts:
        raise GitopsError("%s is inside .git" % rel)
    return r


def sensitive(rel):
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, p) for p in SENSITIVE)


def safe_read(c, rel):
    """The bytes of a project file, None if it does not exist. Refuses links, odd files, secrets."""
    r = clean(rel)
    if sensitive(r):
        raise GitopsError("%s is a sensitive file: the board never copies it" % r)
    # Walk with directory file descriptors and O_NOFOLLOW at EVERY step, so an agent cannot swap a folder for a
    # symlink between a check and the open (root would then read, say, the token into a test copy).
    parts = r.split("/")
    fd = os.open(c["PROJECT"], os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            try:
                st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if stat.S_ISLNK(st.st_mode):
                raise GitopsError("%s is a symbolic link: the board does not follow links (%s)" % (
                    r, "/".join(parts[:i + 1])))
            if not last and not stat.S_ISDIR(st.st_mode):
                return None
            if last and not stat.S_ISREG(st.st_mode):
                raise GitopsError("%s is not a regular file" % r)
            flags = os.O_RDONLY | os.O_NOFOLLOW | (0 if last else os.O_DIRECTORY) | getattr(os, "O_NONBLOCK", 0)
            try:
                nfd = os.open(part, flags, dir_fd=fd)
            except OSError as e:
                raise GitopsError("%s could not be opened safely (%s)" % (r, e.strerror))
            os.close(fd)
            fd = nfd
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise GitopsError("%s is not a regular file" % r)
        with os.fdopen(fd, "rb") as f:
            fd = -1
            return f.read()
    finally:
        if fd >= 0:
            os.close(fd)


def write_into(root, rel, data, mode=0o644):
    """Write (data=None: delete) rel under root without ever following a link inside root."""
    r = clean(rel)
    parts = r.split("/")
    cur = root
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        if os.path.islink(cur) or (os.path.lexists(cur) and not os.path.isdir(cur)):
            os.unlink(cur)
        if not os.path.lexists(cur):
            if data is None:
                return
            os.mkdir(cur, 0o755)
    path = os.path.join(cur, parts[-1])
    if os.path.lexists(path) and (os.path.islink(path) or not os.path.isdir(path)):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)
    if data is not None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)


def ignored(c, paths):
    """The paths the board copy's .gitignore ignores (trusted: it is main's)."""
    if not paths or not os.path.isdir(os.path.join(c["GIT_DIR"], ".git")):
        return set()
    p = git(c, "check-ignore", "--no-index", "--stdin", data="\n".join(paths).encode(), check=False)
    return set(p.stdout.decode().split("\n")) - {""}


def expand(c, paths):
    """Project-relative files: a folder becomes every file under it (in the shared folder and on main)."""
    out = set()
    proj = c["PROJECT"]
    t = tip(c) if is_ready(c) else ""
    main = None if is_ready(c) else main_dir(c)  # no git: main's files are the board's main copy
    for raw in paths:
        if not raw or not raw.strip():
            continue
        r = clean(raw)
        full = os.path.join(proj, r)
        if os.path.isdir(full) and not os.path.islink(full):
            found = []
            for root, dirs, files in os.walk(full):
                dirs[:] = [d for d in dirs if d != ".git" and not os.path.islink(os.path.join(root, d))]
                for n in files + [d for d in os.listdir(root) if os.path.islink(os.path.join(root, d))
                                  and os.path.isdir(os.path.join(root, d))]:
                    found.append(os.path.relpath(os.path.join(root, n), proj).replace(os.sep, "/"))
            drop = ignored(c, found)
            out.update(f for f in found if f not in drop)
            if t:
                p = git(c, "ls-tree", "-r", "--name-only", t, "--", r, check=False)
                out.update(x for x in p.stdout.decode().split("\n") if x)
            mfull = os.path.join(main, r) if main else ""
            if mfull and os.path.isdir(mfull) and not os.path.islink(mfull):
                for root, dirs, files in os.walk(mfull, followlinks=False):
                    out.update(os.path.relpath(os.path.join(root, n), main).replace(os.sep, "/") for n in files)
        else:
            out.add(r)
    return sorted(out)


# ------------------------------------------------------------------ test copies

def check_key(key):
    if not KEY_RE.match(key or ""):
        raise GitopsError("bad key %r" % key)
    return key


def check_run(run_id):
    if not RUN_RE.match(run_id or ""):
        raise GitopsError("bad run id %r" % run_id)
    return run_id


def manifest(c, key):
    try:
        with open(os.path.join(c["HELD_DIR"], check_key(key), "manifest.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise GitopsError("nothing is held for %s (review it again: board test %s)" % (key, key))


def held_bytes(c, key, rel):
    path = os.path.join(c["HELD_DIR"], check_key(key), "files", clean(rel))
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return f.read()


def is_ready(c):
    """Git is set up (the owner ran board git setup). Without it the board keeps its own main copy (below)."""
    return os.path.isfile(os.path.join(c["GIT_CONF_DIR"], "settings"))


# ------------------------------------------------------------------ the board's main copy, when git is not set up
# Without git the checks ran on the shared folder, where other agents' unreviewed work
# lives. Now the board keeps "main" itself: a root-only folder with the project as it was when work started, plus
# every reviewed and passed change. Test copies are built from it exactly as from git's main; a pass merges into it.

MAIN_SKIP = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
MAIN_FILE_MAX = 5 * 1024 * 1024


def main_dir(c):
    return c.get("MAIN_DIR") or os.path.join(os.path.dirname(c["HELD_DIR"].rstrip("/")), "main")


def main_init(c, exclude=()):
    """Make the main copy once: the shared folder's files, minus `exclude` (files and folders of work not done yet:
    the board names them). Links, secrets and odd files are never copied. -> {"state": "exists"|"made", "files"}"""
    top = main_dir(c)
    if os.path.isdir(top):
        return {"state": "exists"}
    skip = {clean(x).rstrip("/") for x in exclude if x}
    tmp = top + ".new-%s" % secrets.token_hex(4)
    os.makedirs(tmp, 0o700)
    n = 0
    try:
        for root, dirs, files in os.walk(c["PROJECT"], followlinks=False):
            rel_root = os.path.relpath(root, c["PROJECT"]).replace(os.sep, "/")
            rel_root = "" if rel_root == "." else rel_root
            dirs[:] = [d for d in dirs if d not in MAIN_SKIP and not os.path.islink(os.path.join(root, d))
                       and (rel_root + "/" + d).lstrip("/") not in skip]
            for name in files:
                rel = (rel_root + "/" + name).lstrip("/")
                if rel in skip or any(rel.startswith(s + "/") for s in skip):
                    continue
                path = os.path.join(root, name)
                try:
                    if os.path.islink(path) or os.path.getsize(path) > MAIN_FILE_MAX:
                        continue
                    data = safe_read(c, rel)
                except (GitopsError, OSError, ValueError):
                    continue
                if data is not None:
                    write_into(tmp, rel, data, 0o600)
                    n += 1
        os.rename(tmp, top)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {"state": "made", "files": n}


def merge_local(c, key):
    """A passed review without git: the held bytes (absent = deleted) go into the main copy. -> state "merged"."""
    man = manifest(c, key)
    top = main_dir(c)
    if not os.path.isdir(top):
        main_init(c)
    for f, h in sorted(man["files"].items()):
        write_into(top, f, held_bytes(c, key, f) if h else None, 0o600)
    return {"state": "merged", "hash": sha(json.dumps(man["files"], sort_keys=True).encode())[:7]}


def copy_main_into(c, dest):
    top = main_dir(c)
    if not os.path.isdir(top):
        main_init(c)
    for root, dirs, files in os.walk(top, followlinks=False):
        rel_root = os.path.relpath(root, top).replace(os.sep, "/")
        for name in files:
            rel = name if rel_root == "." else rel_root + "/" + name
            path = os.path.join(root, name)
            if os.path.islink(path):
                continue
            with open(path, "rb") as f:
                write_into(dest, rel, f.read())


def extract_main(c, dest):
    if not is_ready(c):
        copy_main_into(c, dest)
        return
    t = tip(c)
    if not t:
        return
    p = git(c, "archive", "--format=tar", t)
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tar:
        for m in tar.getmembers():
            n = m.name
            if n.startswith("/") or ".." in n.split("/") or not (m.isfile() or m.isdir() or m.issym()):
                continue
            tar.extract(m, dest)


def build_test_copy(c, files, source):
    """main + the files (absent = deleted) + read-only links for test_links -> run id."""
    if source != "shared" and not source.startswith("held:"):
        raise GitopsError("bad source %r" % source)
    key = check_key(source[5:]) if source.startswith("held:") else None
    run_id = secrets.token_hex(8)
    top = os.path.join(c["RUNS_DIR"], run_id)
    base = os.path.join(top, "base")
    os.makedirs(base, 0o700)
    os.chmod(top, 0o711)
    try:
        extract_main(c, base)
        for f in files:
            write_into(base, f, held_bytes(c, key, f) if key else safe_read(c, f))
        for name in config(c).get("test_links", []) or []:
            n = clean(name)
            src = os.path.join(c["PROJECT"], n)
            dst = os.path.join(base, n)
            if os.path.exists(src) and not os.path.lexists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.symlink(src, dst)
    except Exception:
        shutil.rmtree(top, ignore_errors=True)
        raise
    return run_id


def fresh_work_dir(c, run_id):
    top = os.path.join(c["RUNS_DIR"], check_run(run_id))
    base = os.path.join(top, "base")
    if not os.path.isdir(base):
        raise GitopsError("no test copy %s" % run_id)
    n = 1
    while os.path.lexists(os.path.join(top, "work-%d" % n)):
        n += 1
    work = os.path.join(top, "work-%d" % n)
    shutil.copytree(base, work, symlinks=True)
    os.chmod(work, 0o700)
    chown_tree(c, work, "SANDBOX_USER")
    return work


def end_test(c, run_id):
    shutil.rmtree(os.path.join(c["RUNS_DIR"], check_run(run_id)), ignore_errors=True)


# ------------------------------------------------------------------ review copies

REVIEW_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")


def review_path(c, name):
    if not REVIEW_RE.match(name or ""):
        raise GitopsError("bad review name %r" % name)
    return os.path.join(c["RUNS_DIR"], "review", name)


def review_dir(c, name, run=None, project=None):
    """The reviewer's own copy of the code under review, kept across its commands until the review ends: test copy
    `run` (main + the held bytes) when git is set up, else a snapshot of the project (without .git). Owned by the
    sandbox user, 0700: a reviewer's command runs there as sandbox, so it can never change the project."""
    d = review_path(c, name)
    if os.path.isdir(d):
        return d
    top = os.path.dirname(d)
    os.makedirs(top, 0o711, exist_ok=True)
    tmp = d + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    if run:
        shutil.copytree(os.path.join(c["RUNS_DIR"], check_run(run), "base"), tmp, symlinks=True)
    elif project:
        shutil.copytree(project, tmp, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    else:
        raise GitopsError("a review copy needs a test copy or the project folder")
    os.chmod(tmp, 0o700)
    chown_tree(c, tmp, "SANDBOX_USER")
    os.rename(tmp, d)
    return d


def review_end(c, name, run=None):
    shutil.rmtree(review_path(c, name), ignore_errors=True)
    if run:
        end_test(c, run)


# ------------------------------------------------------------------ held bytes

def sha(data):
    return hashlib.sha256(data).hexdigest()


def hold(c, key, files):
    top = os.path.join(c["HELD_DIR"], check_key(key))
    shutil.rmtree(top, ignore_errors=True)
    os.makedirs(os.path.join(top, "files"), 0o700)
    os.chmod(top, 0o700)
    man = {"base": tip(c) if is_ready(c) else "", "files": {}}
    try:
        for f in files:
            r = clean(f)
            data = safe_read(c, r)
            man["files"][r] = None if data is None else sha(data)
            if data is not None:
                write_into(os.path.join(top, "files"), r, data, 0o600)
    except Exception:
        shutil.rmtree(top, ignore_errors=True)
        raise
    with open(os.path.join(top, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, sort_keys=True)
    return man


def changed_since_hold(c, key):
    out = []
    for f, h in sorted(manifest(c, key)["files"].items()):
        try:
            data = safe_read(c, f)
        except GitopsError:
            out.append(f)
            continue
        if (None if data is None else sha(data)) != h:
            out.append(f)
    return out


def drop_held(c, key):
    shutil.rmtree(os.path.join(c["HELD_DIR"], check_key(key)), ignore_errors=True)


def sensitive_hits(files, patterns):
    hits = []
    for f in files:
        name = f.rsplit("/", 1)[-1]
        for p in patterns:
            if p.endswith("/"):
                hit = f.startswith(p) or ("/" + p) in ("/" + f)
            else:
                hit = fnmatch.fnmatch(f, p) or fnmatch.fnmatch(name, p)
            if hit:
                hits.append(f)
                break
    return hits


# ------------------------------------------------------------------ commit, push, sync

def auth_env(c):
    if c.get("PUSH_SOCKET"):
        return {}  # no token here
    ask = c.get("ASKPASS") or os.path.join(c["GIT_CONF_DIR"], "askpass.sh")
    if not os.path.isfile(ask):
        return {}
    return {"GIT_ASKPASS": ask, "DMAOS_GIT_TOKEN": os.path.join(c["GIT_CONF_DIR"], "token")}


def err_text(c, p):
    return redact(c, (p.stderr or p.stdout or b"").decode("utf-8", "replace").strip())


def commit_push(c, key, message):
    """Commit the held bytes of `key` on top of GitHub's latest main, as the owner, and push.
    -> {"state": "pushed", "hash", "commit"} | {"state": "held", "reason"} | {"state": "empty"}"""
    man = manifest(c, key)
    s = settings(c)
    if not s.get("NAME") or not s.get("EMAIL"):
        raise GitopsError("git is not set up: board git setup --owner")
    for _ in (1, 2):
        res = attempt_push(c, key, man, s, message)
        if res != "rejected":
            return res
    return {"state": "held", "reason": "GitHub rejected the push twice (someone pushed at the same moment?): "
                                       "board push retry %s --owner" % key}


def same_repo(a, b):
    def norm(u):
        u = (u or "").strip().rstrip("/")
        return u[:-4] if u.endswith(".git") else u
    return norm(a) == norm(b)


def near_fetch(c, br):
    p = git(c, "fetch", "-q", "--prune", "origin", env=auth_env(c), check=False)
    return "could not reach GitHub: %s" % err_text(c, p) if p.returncode else ""


def near_push(c, br, remote):
    "None (it is on GitHub), the word rejected, or a held result."
    p = git(c, "push", "-q", "origin", "HEAD:refs/heads/%s" % br, env=auth_env(c), check=False)
    if not p.returncode:
        return None
    text = err_text(c, p)
    if "rejected]" in text or "non-fast-forward" in text or "fetch first" in text:
        return "rejected"
    return {"state": "held", "reason": "push failed: %s" % text}


def shared_origin(c):
    """The shared folder's origin URL, read with an agent's rights (it is agent-writable)."""
    proj = c["PROJECT"]
    p = run(c, "SYNC_USER", GIT + ["-c", "safe.directory=%s" % proj, "remote", "get-url", "origin"], cwd=proj,
            check=False)
    return p.stdout.decode().strip() if p.returncode == 0 else ""


def attempt_push(c, key, man, s, message):
    br, elsewhere = s["BRANCH"], bool(c.get("PUSH_SOCKET"))  # the token is in its own container
    if s.get("URL") and not same_repo(shared_origin(c), s["URL"]):  # safety guard: right folder, right repository
        return {"state": "held", "reason": "the project folder is not a clone of %s: board project add <name> "
                                           "--owner makes one" % s["URL"]}
    if s.get("URL"):
        git(c, "remote", "set-url", "origin", s["URL"], check=False)
    bad = (far_fetch if elsewhere else near_fetch)(c, br)
    if bad:
        return {"state": "held", "reason": bad}
    remote = tip(c, br)
    files = man["files"]
    odd = sorted(f for f in files if PATTERN_RE.search(f))
    if odd:  # the review and the commit must name the same files: no names git could read as patterns
        return {"state": "held", "reason": "these names have characters git reads as patterns (* ? [ ] : or a "
                                           "leading !): %s" % ", ".join(odd[:5])}
    if man["base"] and remote and remote != man["base"]:
        p = git(c, "diff", "--name-only", man["base"], remote, "--", *sorted(files), check=False)
        changed = [x for x in p.stdout.decode().split("\n") if x]
        if p.returncode or changed:
            return {"state": "held", "reason": "main on GitHub changed %s since the review started: send it back "
                    "for a new review (board push reject %s --owner --reason ...)" % (
                        ", ".join(changed) or "(could not compare)", key)}
    if remote:
        git(c, "checkout", "-q", "-f", "-B", br, remote)
    else:
        git(c, "checkout", "-q", "-f", "--orphan", br, check=False)
        git(c, "rm", "-r", "-q", "--cached", "--ignore-unmatch", ".", check=False)
    git(c, "clean", "-f", "-d", "-x", "-q")
    for f, h in files.items():
        write_into(c["GIT_DIR"], f, held_bytes(c, key, f) if h else None)
    chown_tree(c, c["GIT_DIR"], "GIT_USER", skip_git=True)
    present = sorted(f for f, h in files.items() if h)
    absent = sorted(f for f, h in files.items() if not h)
    if present:
        git(c, "add", "-A", "-f", "--", *present)
    if absent:
        git(c, "rm", "-q", "--cached", "--ignore-unmatch", "--", *absent)
    if git(c, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return {"state": "empty"}
    staged = [x for x in git(c, "diff", "--cached", "--name-only", "-z").stdout.decode("utf-8", "replace").split("\0")
              if x]
    extra = sorted(set(staged) - set(files))
    if extra:  # defence in depth: nothing outside the held manifest is ever committed
        return {"state": "held", "reason": "the commit would touch files that were not reviewed: %s" %
                ", ".join(extra[:5])}
    who = {"GIT_AUTHOR_NAME": s["NAME"], "GIT_AUTHOR_EMAIL": s["EMAIL"],
           "GIT_COMMITTER_NAME": s["NAME"], "GIT_COMMITTER_EMAIL": s["EMAIL"]}
    git(c, "commit", "-q", "--no-verify", "-m", message, env=who)
    res = (far_push if elsewhere else near_push)(c, br, remote)
    if res:
        return res
    full = git(c, "rev-parse", "HEAD").stdout.decode().strip()
    return {"state": "pushed", "hash": full[:7], "commit": full}


def far(c, req, bundle=None, folder=None):
    """One request to the token's container (setup/pushd.py), when the board has no token itself. -> (answer, bundle)"""
    import pushd
    try:
        res, got = pushd.ask(c["PUSH_SOCKET"], dict(req, project=c["PUSH_NAME"]), bundle, folder)
    except (OSError, ValueError) as e:
        raise GitopsError("the container that holds the token does not answer (%s). On your PC, in the DMAOS folder: "
                          "docker compose up -d" % e)
    if not res.get("ok"):
        raise GitopsError(redact(c, str(res.get("error") or "the token's container refused")))
    return res, got


@contextlib.contextmanager
def handover(c):
    """A folder for one bundle, readable by the git user."""
    top = os.path.join(c["RUNS_DIR"], "sync-" + secrets.token_hex(8))
    os.makedirs(top, 0o711)
    try:
        chown_tree(c, top, "GIT_USER")
        yield top
    finally:
        shutil.rmtree(top, ignore_errors=True)


def far_fetch(c, br):
    """GitHub's main, brought as a bundle by the token's container -> an error text or ""."""
    with handover(c) as top:
        try:
            res, bundle = far(c, {"op": "fetch", "have": tip(c, br)}, folder=top)
            if bundle:
                chown_tree(c, top, "GIT_USER")
                git(c, "fetch", "-q", "--no-tags", bundle, "+refs/github/%s:refs/remotes/origin/%s" % (br, br))
        except GitopsError as e:
            return str(e)
        return "" if tip(c, br) == res["tip"] else "main arrived incomplete from the token's container"


def far_push(c, br, remote):
    """Hands the one new commit over -> None (it is on GitHub), "rejected", or a held result."""
    new = git(c, "rev-parse", "HEAD").stdout.decode().strip()
    with handover(c) as top:
        bundle = os.path.join(top, "main.bundle")
        git(c, "bundle", "create", "-q", bundle, "refs/heads/%s" % br, *(["^" + remote] if remote else []))
        try:
            res, _ = far(c, {"op": "push", "tip": new}, bundle, top)
        except GitopsError as e:
            return {"state": "held", "reason": str(e)}
    if res.get("state") == "rejected":
        return "rejected"
    if res.get("state") != "pushed":
        return {"state": "held", "reason": redact(c, str(res.get("reason") or "the push was refused"))}
    git(c, "update-ref", "refs/remotes/origin/%s" % br, new)
    return None


def first_copy(c):
    """The board's own copy of the repository, when the token's container brings it."""
    s = settings(c)
    if not os.path.isdir(os.path.join(c["GIT_DIR"], ".git")):
        os.makedirs(c["GIT_DIR"], 0o755, exist_ok=True)
        chown_tree(c, c["GIT_DIR"], "GIT_USER")
        git(c, "init", "-q", "-b", s["BRANCH"])
        git(c, "remote", "add", "origin", s["URL"])
    git(c, "remote", "set-url", "origin", s["URL"])
    bad = far_fetch(c, s["BRANCH"])
    if bad:
        raise GitopsError(bad)
    if tip(c, s["BRANCH"]):
        git(c, "checkout", "-q", "-f", "-B", s["BRANCH"], tip(c, s["BRANCH"]))


def sync_shared(c, commit):
    """Move the shared folder's main to the pushed commit (index follows, working files untouched), as SYNC_USER."""
    br = settings(c)["BRANCH"]
    proj = c["PROJECT"]

    def sg(*a, check=True):
        return run(c, "SYNC_USER", GIT + ["-c", "safe.directory=%s" % proj] + list(a), cwd=proj, check=check)
    head = sg("symbolic-ref", "-q", "HEAD", check=False).stdout.decode().strip()
    if head != "refs/heads/%s" % br:
        return "shared folder is not on %s: its git was left alone" % br
    # Send only what the shared folder lacks: the commits after its own main. Its main is agent-writable, so it is
    # used only if it is a plain 40-hex commit id the board copy knows (never as a free-form argument); anything
    # else (an agent's own commit, a rewritten history) falls back to the full bundle. It can change only how much
    # is sent, never what is pushed or who can write where.
    have = sg("rev-parse", "-q", "--verify", "refs/heads/%s^{commit}" % br, check=False).stdout.decode().strip()
    if have == commit:
        return "synced (nothing new)"
    known = bool(re.fullmatch(r"[0-9a-f]{40}", have)) and \
        git(c, "merge-base", "--is-ancestor", have, br, check=False).returncode == 0
    top = os.path.join(c["RUNS_DIR"], "sync-" + secrets.token_hex(8))
    os.makedirs(top, 0o711)
    try:
        chown_tree(c, top, "GIT_USER")
        bundle = os.path.join(top, "main.bundle")
        mode = "full"
        if known:
            git(c, "bundle", "create", "-q", bundle, br, "^" + have)
            os.chmod(bundle, 0o644)
            if sg("fetch", "-q", bundle, br, check=False).returncode == 0:
                n = git(c, "rev-list", "--count", "%s..%s" % (have, br)).stdout.decode().strip()
                mode = "incremental: %s new commit%s" % (n, "" if n == "1" else "s")
            os.unlink(bundle)
        if mode == "full":
            git(c, "bundle", "create", "-q", bundle, br)
            os.chmod(bundle, 0o644)
            sg("fetch", "-q", bundle, br)
        got = sg("rev-parse", "FETCH_HEAD").stdout.decode().strip()
        if got != commit:
            return "the board copy moved on (%s): shared folder not synced" % got[:7]
        if have and sg("merge-base", have, got, check=False).returncode != 0:
            return "shared folder's main shares no history with %s: left alone" % (settings(c).get("URL") or "main")
        sg("update-ref", "refs/heads/%s" % br, got)
        sg("reset", "-q", "--no-refresh")
    except GitopsError as e:
        return "shared folder not synced: %s" % e
    finally:
        shutil.rmtree(top, ignore_errors=True)
    return "synced (%s)" % mode


def outside(c):
    """Paths that differ from main in the shared folder (changed, deleted or new; ignored files left out), as
    SYNC_USER. The board drops the ones a task declared: the rest are "not pushed"."""
    proj = c["PROJECT"]
    p = run(c, "SYNC_USER", GIT + ["-c", "safe.directory=%s" % proj, "status", "--porcelain=v1", "-z", "-uall",
                                   "--no-renames"], cwd=proj, check=False)
    if p.returncode:
        return []
    out = []
    for item in p.stdout.decode("utf-8", "replace").split("\0"):
        if len(item) > 3:
            out.append(item[3:])
    return sorted(set(out))


def dispatch(c, req):
    """One git-socket request -> result dict (the caller adds ok). Shared by boardd and the tests' in-process mode."""
    op = req.get("op")
    files = [str(x) for x in (req.get("files") or [])]
    key = str(req.get("key") or "")
    if op == "prepare-test":
        return {"run": build_test_copy(c, files, str(req.get("source") or "shared"))}
    if op == "work":
        return {"dir": fresh_work_dir(c, str(req.get("run") or ""))}
    if op == "end-test":
        end_test(c, str(req.get("run") or ""))
        return {}
    if op == "review-dir":
        return {"dir": review_dir(c, str(req.get("name") or ""), str(req.get("run") or "") or None,
                                  req.get("project") or None)}
    if op == "review-end":
        review_end(c, str(req.get("name") or ""), str(req.get("run") or "") or None)
        return {}
    if op == "expand":
        return {"files": expand(c, files)}
    if op == "hits":
        return {"files": sensitive_hits(files, config(c).get("sensitive_paths") or SENSITIVE_PATHS)}
    if op == "hold":
        return {"manifest": hold(c, key, files)}
    if op == "held":
        try:
            return {"manifest": manifest(c, key)}
        except GitopsError:
            return {"manifest": None}
    if op == "changed":
        return {"files": changed_since_hold(c, key)}
    if op == "drop":
        drop_held(c, key)
        return {}
    if op == "commit-push":
        return commit_push(c, key, str(req.get("message") or ""))
    if op == "merge-local":
        return merge_local(c, key)
    if op == "main-init":
        return main_init(c, [str(x) for x in (req.get("exclude") or [])])
    if op == "ready":
        return {"ready": is_ready(c)}
    if op == "sync":
        return {"result": sync_shared(c, str(req.get("commit") or ""))}
    if op == "outside":
        return {"files": outside(c)}
    if op == "status":
        ready = os.path.isfile(os.path.join(c["GIT_CONF_DIR"], "settings"))
        st = {k: v for k, v in settings(c).items() if k in ("URL", "NAME", "EMAIL", "BRANCH")}
        p = git(c, "log", "-1", "--format=%h %s", check=False) if os.path.isdir(c["GIT_DIR"]) else None
        return {"settings": st, "ready": ready, "last": p.stdout.decode().strip() if p and p.returncode == 0 else ""}
    raise GitopsError("unknown git op %r" % op)
