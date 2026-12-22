#!/usr/bin/env python3
"""pushd - the only program that holds the GitHub token, alone in its own container.  MIT License (see LICENSE).

The board has no token and no network. It asks here, over a Unix socket on a shared volume, for two things: "what is new
on main" and "put this one commit on top of main". What crosses the socket is a small JSON line and a git bundle, never a
folder, a URL or a command. The rules, whatever the board says (it may be hijacked):
  * the repository's address stands here, typed by the owner: the token goes nowhere else;
  * one commit at a time, on top of GitHub's own main: history is never rewritten, no other branch is touched;
  * once the board reports a break-in nothing is pushed until the owner unlocks it from the PC;
  * every push is one line in this container's log, which nothing in the board can change.
It protects the token, not main: a hijacked board can still ask for a push of its own.

  PUSH_DIR/projects/<NAME>/settings  URL and branch        PUSH_DIR/projects/<NAME>/token   the token (0600)
  PUSH_DIR/projects/<NAME>/repo.git  a bare copy, no files PUSH_DIR/halted, push.log
"""
import json
import os
import re
import socket
import socketserver
import struct
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")  # = projects.NAME_RE
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_LINE, MAX_BUNDLE = 64 * 1024, 1024 * 1024 * 1024
WAIT = 300.0                 # seconds one step of a request may take: a first copy of a big repository
FIRST = 10.0                 # seconds for its first line, and how many calls may be open at once
SLOTS = threading.BoundedSemaphore(40)
BUSY = threading.Lock()      # git works on one request at a time; "halt" never waits for it


# ------------------------------------------------------------------ the line between the two containers

def send(s, head, blob=None):
    """blob: a path (its bytes follow the line) or None."""
    size = os.path.getsize(blob) if blob else 0
    s.sendall((json.dumps(dict(head, bytes=size)) + "\n").encode())
    if blob:
        with open(blob, "rb") as f:
            s.sendfile(f)


def receive(s, folder):
    """-> (head, the path of the bytes that came with it, or None)."""
    line = b""
    while not line.endswith(b"\n"):
        c = s.recv(1)
        if not c or len(line) > MAX_LINE:
            raise ValueError("no complete answer" if not c else "line too long")
        line += c
    head = json.loads(line)
    left = head.get("bytes", 0) if isinstance(head, dict) else None
    if not isinstance(left, int) or not 0 <= left <= MAX_BUNDLE:
        raise ValueError("bad line")
    if not left:
        return head, None
    s.settimeout(WAIT)
    fd, path = tempfile.mkstemp(suffix=".bundle", dir=folder)
    with os.fdopen(fd, "wb") as f:
        while left:
            data = s.recv(min(left, 1 << 20))
            if not data:
                raise ValueError("the bundle broke off")
            f.write(data)
            left -= len(data)
    return head, path


def ask(sock, req, blob=None, folder=None, wait=WAIT):
    """The board's side: one request -> (answer, bundle path or None)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(wait)
        s.connect(sock)
        send(s, req, blob)
        return receive(s, folder)


# ------------------------------------------------------------------ the folder the owner fills (dmaos-setup)

def place(top, name):
    if not NAME_RE.match(name or ""):
        raise ValueError("bad project name")
    return os.path.join(top, "projects", name)


def save(top, name, url, token, uid=None):
    """Root in the setup container: this project's address and, when given, its token."""
    d = place(top, name)
    os.makedirs(d, mode=0o700, exist_ok=True)
    for f, text in (("settings", "URL=%s\nBRANCH=main\n" % url), ("token", token and token + "\n")):
        if text:
            fd, tmp = tempfile.mkstemp(dir=d)  # 0600
            with os.fdopen(fd, "w", encoding="utf-8") as h:
                h.write(text)
            os.replace(tmp, os.path.join(d, f))
    if uid is not None:
        for p in (os.path.join(top, "projects"), d, os.path.join(d, "settings"), os.path.join(d, "token")):
            if os.path.lexists(p):
                os.lchown(p, uid, uid)


# ------------------------------------------------------------------ the service

def plain(text, n):
    """What came from the board, as one harmless line for the log."""
    return ascii(str(text)[:n])[1:-1]


class Push:
    def __init__(self, top):
        sys.path.insert(0, HERE)
        import gitops
        self.top, self.g = top, gitops

    def halted(self):
        try:
            with open(os.path.join(self.top, "halted"), encoding="utf-8") as f:
                return f.read().strip() or "a break-in"
        except FileNotFoundError:
            return ""

    def log(self, text):
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
        print(line, flush=True)
        with open(os.path.join(self.top, "push.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def halt(self, reason):
        """Everybody who reaches the socket may stop the pushes; only the owner starts them again, from the PC."""
        if not self.halted():
            with open(os.path.join(self.top, "halted"), "w", encoding="utf-8") as f:
                f.write(plain(reason, 200))
            self.log("HALTED, nothing is pushed any more: %s" % plain(reason, 200))
        return {"ok": True, "halted": self.halted()}

    def conf(self, name):
        d = place(self.top, name)
        if not os.path.isfile(os.path.join(d, "token")):
            raise self.g.GitopsError("no token for the project %s yet: docker compose run --rm setup token" % name)
        c = {"GIT_CONF_DIR": d, "GIT_DIR": os.path.join(d, "repo.git"), "ASKPASS": os.path.join(HERE, "askpass.sh")}
        return c, self.g.settings(c)

    def main(self, c, s):
        """GitHub's main as it is now -> its commit, "" for an empty repository."""
        git = self.g.git
        if not os.path.isdir(c["GIT_DIR"]):
            self.g.run(c, "", self.g.GIT + ["init", "-q", "--bare", c["GIT_DIR"]])
        p = git(c, "fetch", "-q", "--prune", "--no-tags", s["URL"], "+refs/heads/%s*:refs/github/%s*" % (s["BRANCH"], s["BRANCH"]),
                env=self.g.auth_env(c), check=False)
        if p.returncode:
            raise self.g.GitopsError("could not reach GitHub: %s" % self.g.err_text(c, p))
        return self.commit(c, "refs/github/%s" % s["BRANCH"])

    def commit(self, c, ref):
        p = self.g.git(c, "rev-parse", "-q", "--verify", ref + "^{commit}", check=False)
        return p.stdout.decode().strip() if p.returncode == 0 else ""

    def above(self, c, old, new):
        return self.g.git(c, "merge-base", "--is-ancestor", old, new, check=False).returncode == 0

    def fetch(self, name, have, tmp):
        c, s = self.conf(name)
        tip = self.main(c, s)
        if not tip or tip == have:
            return {"ok": True, "tip": tip}, None
        known = COMMIT_RE.match(have or "") and self.commit(c, have) and self.above(c, have, tip)
        out = os.path.join(tmp, "main.bundle")
        self.g.git(c, "bundle", "create", "-q", out, "refs/github/%s" % s["BRANCH"], *(["^" + have] if known else []))
        return {"ok": True, "tip": tip}, out

    def push(self, name, tip, bundle):
        c, s = self.conf(name)
        g, git = self.g, self.g.git
        if not bundle or not COMMIT_RE.match(tip or ""):
            raise g.GitopsError("a push needs one commit")
        old = self.main(c, s)
        git(c, "-c", "fetch.fsckObjects=true", "fetch", "-q", "--no-tags", bundle, "+refs/heads/%s:refs/board/new" % s["BRANCH"])
        if self.commit(c, "refs/board/new") != tip:
            raise g.GitopsError("the bundle holds another commit than the one that was named")
        if old and not self.above(c, old, tip):
            return {"ok": True, "state": "rejected"}
        n = git(c, "rev-list", "--count", tip, *(["^" + old] if old else [])).stdout.decode().strip()
        if n != "1":
            raise g.GitopsError("one commit at a time on top of main, not %s" % n)
        files = [x for x in git(c, "show", "--format=", "--name-only", "-z", tip).stdout.decode("utf-8", "replace").split("\0") if x]
        title = git(c, "log", "-1", "--format=%s", tip).stdout.decode("utf-8", "replace").strip()
        what = "%s %s %s (%d files: %s)" % (name, tip[:7], plain(title, 80), len(files), plain(", ".join(files), 400))
        if self.halted():  # asked last: the board may have been locked while this was on its way
            self.log("REFUSED while halted: %s" % what)
            return {"ok": True, "state": "held", "reason": self.stopped()}
        p = git(c, "push", "-q", s["URL"], "%s:refs/heads/%s" % (tip, s["BRANCH"]), env=g.auth_env(c), check=False)
        if p.returncode:
            text = g.err_text(c, p)
            if "rejected]" in text or "non-fast-forward" in text or "fetch first" in text:
                return {"ok": True, "state": "rejected"}
            return {"ok": True, "state": "held", "reason": "push failed: %s" % text}
        self.log("PUSHED %s" % what)
        return {"ok": True, "state": "pushed"}

    def stopped(self):
        return "pushes are stopped (%s): docker compose run --rm setup unlock" % self.halted()

    def answer(self, req, bundle, tmp):
        op, name = req.get("op"), str(req.get("project") or "")
        if op == "halt":
            return self.halt(str(req.get("reason") or "")), None
        if op == "status":
            c, s = self.conf(name)
            return {"ok": True, "url": s.get("URL", ""), "halted": self.halted()}, None
        with BUSY:
            if op == "fetch":
                return self.fetch(name, str(req.get("have") or ""), tmp)
            if op == "push":
                return self.push(name, str(req.get("tip") or ""), bundle), None
        raise ValueError("unknown request")


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        s, p = self.request, self.server.push
        _, uid, _ = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        if uid not in (0, os.geteuid()):  # the socket's own rights say the same
            return
        s.settimeout(FIRST)
        with tempfile.TemporaryDirectory(prefix="request-", dir=p.top) as tmp:
            try:
                req, bundle = receive(s, tmp)
                res, out = p.answer(req, bundle, tmp)
            except (p.g.GitopsError, ValueError, OSError, KeyError, TypeError) as e:
                res, out = {"ok": False, "error": p.g.TOKEN_RE.sub("***", str(e))[:2000]}, None
            try:
                s.settimeout(WAIT)
                send(s, res, out)
            except OSError:
                pass  # the board did not wait


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads, request_queue_size = True, 128

    def process_request(self, request, client_address):
        if SLOTS.acquire(blocking=False):
            super().process_request(request, client_address)
        else:
            self.shutdown_request(request)  # a flood: who means it asks again

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            SLOTS.release()


def serve(top, sock):
    try:
        os.unlink(sock)  # left over from the last start
    except FileNotFoundError:
        pass
    os.umask(0o077)
    with Server(sock, Handler) as srv:
        srv.push = Push(top)
        srv.push.log("ready%s" % (", but " + srv.push.stopped() if srv.push.halted() else ""))
        srv.serve_forever()


if __name__ == "__main__":
    serve(os.environ.get("PUSH_DIR", "/var/lib/dmaos-push"), os.environ.get("PUSH_SOCKET", "/var/lib/dmaos-link/push.sock"))
