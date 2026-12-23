#!/usr/bin/env python3
"""board - client for the enforced-identity board (R6). Installed as /usr/local/bin/board.  MIT License.

Agents type plain commands (`board status`, `board submit M1 ...`). They never type or hold an ID: the board service
learns the caller's OS user from the kernel and looks up that user's ID itself. This client only relays the command
and the output; it reads no ID file and sends no secret for agents.

Root (the owner, Docker Desktop Exec tab):
  board admin ...         runs locally as root (identities, regen, failures, reset-board)
  board ... --as owner    asks for the owner credential (hidden input), or reads BOARD_OWNER_ID if exported in the
                          Exec tab session. The credential is never stored.
  board status            works without identity (read-only view)
"""
import getpass
import json
import os
import socket
import struct
import subprocess
import sys
import time

CONF = os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env")
OWNER_CMDS = ("agent", "service", "update", "check-walls", "git", "project")  # = board_help.OWNER_CMDS
REFUSAL = "owner command: run it as root in the Docker Desktop Exec tab"
HINT = "use board help --owner / board help --agent to view board commands"  # = board_help.HINT



def owner_flag(argv):
    """--owner, the owner's one flag: on owner commands and admin it means --yes (do it), on everything else
    --as owner (root plus the owner credential are still checked). help --owner is help's own flag."""
    if "--owner" not in argv or argv[:1] == ["help"]:
        return list(argv)
    to = ["--yes"] if argv[:1] and (argv[0] in OWNER_CMDS or argv[0] == "admin") else ["--as", "owner"]
    out = []
    for x in argv:
        out.extend(to if x == "--owner" else [x])
    return out


def conf():
    c = {}
    try:
        with open(CONF, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    c[k.strip()] = v.strip().strip('"')
    except OSError:
        sys.exit("board: not set up yet. The owner, on the PC in the DMAOS folder: docker compose run --rm setup" if image() else
                 "board: %s is missing; the owner runs setup.sh install" % CONF)
    return c


def image():
    """The code came with the image, so this container is one of compose.yaml's. (Agents cannot look into /opt/dmaos.)"""
    return os.path.exists("/usr/local/sbin/dmaos-entrypoint")


def wants_owner(argv):
    for i, x in enumerate(argv):
        if x.lower() == "--as=owner" or (x == "--as" and i + 1 < len(argv) and argv[i + 1].lower() == "owner"):
            return True
    return False


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def run_admin(argv, c):
    """board admin ... locally as root (identities live in the root-only store)."""
    env = dict(os.environ, BOARD_DB=c["BOARD_DB"], BOARD_ROOT=c["PROJECT"], BOARD_OUT=c["BOARD_OUT"],
               BOARD_ID_DIR=c["ID_DIR"], PYTHONDONTWRITEBYTECODE="1")
    ids = os.path.join(c.get("STATE_DIR") or os.path.dirname(CONF), "identities.db")
    if os.path.isfile(ids):  # the service makes it at its first start
        env["BOARD_IDENTITIES"] = ids
    for k in ("BOARD_HARDENED", "BOARD_PEER_USER", "BOARD_PRESENTED_ID", "BOARD_RUNNER", "BOARD_OWNER_ID"):
        env.pop(k, None)
    sys.stdout.flush()
    rc = subprocess.call([sys.executable, os.path.join(c["CODE"], "board.py")] + argv, env=env)
    # root may have created database side files; give them back to the service user
    subprocess.call(["chown", "-R", "boardsvc:boardsvc", os.path.dirname(c["BOARD_DB"])], stderr=subprocess.DEVNULL)
    return rc


def call(cmd, env=None):
    sys.stdout.flush()
    env = dict(os.environ if env is None else env)
    env.pop("BOARD_OWNER_ID", None)  # the owner credential is for the board socket only, never for a child command
    return subprocess.call(cmd, env=env)


def agent_help(c):
    """board agent add help: how to add agents (Claude Code in a terminal, one terminal = one agent). Runs nothing."""
    print("""HOW TO ADD AGENTS (Claude Code in a terminal; each terminal is one agent)

DMAOS never asks for, sees or stores your Claude sign-in or API key: you sign in to Claude Code yourself.

Once, on your PC:
  1. Install Claude Code (claude.com/claude-code) and sign in with your own plan or API key.
  2. The agent folder: use the agent folder of your own clone of the DMAOS repository on your PC (the clone you
     made with git). Do NOT copy it out of the container: files there can be changed by agents, and this folder's
     settings decide what your Claude Code is allowed to do.
     It holds two settings files: .mcp.json connects Claude Code to DMAOS, and .claude/settings.json
     switches off Claude Code's own PC tools (Bash, Read, Edit, Write ...), so agents work only inside the container.

Each agent (as many as you want, up to 9), in its own terminal:
  cd "<your DMAOS clone>\\agent"
  claude
  The board gives that session an agent (A1, A2 ...) by itself: no IDs, no config edits.
  Type /mcp in it to see that dmaos is connected. You get "A3 joined" in your board news and a dashboard popup.
  All sessions use your one account, so they share its usage limit.

An agent dropped: run claude again in that folder. If that agent still holds claimed work, the new session
comes back as the same agent (claude --continue also brings back its conversation).

Example: two agents = two PowerShell windows, each running:
  cd "<your DMAOS clone>\\agent"; claude""")
    return 0


def owner_command(argv, c):
    """The owner's commands (board help --owner). None when argv is not one of them."""
    if not argv or argv[0] not in OWNER_CMDS:
        return None
    if os.geteuid() != 0:
        print(REFUSAL)
        return 1
    yes, words, skip = False, [], False
    for x in argv:
        if skip:
            skip = False
        elif x == "--yes":
            yes = True
        elif x == "--as":
            skip = True  # a habitual --as owner: these commands need no identity, root is the check
        elif not x.startswith("--as="):
            words.append(x)
    setup = ["sh", os.path.join(c["CODE"], "setup", "setup.sh")]
    flag = ["--yes"] if yes else []
    cmd, act, arg = words[0], (words[1:2] or [""])[0], words[2:3]
    if cmd == "agent" and act == "add" and arg == ["help"]:
        return agent_help(c)
    if cmd == "agent" and act == "add" and arg:
        return call(setup + ["add-agent"] + arg + flag)
    if cmd == "agent" and act == "new-id" and arg:
        if yes and arg[0].lower() != "owner":
            return ask(["admin", "regen", arg[0]], c, True)  # the service wants the owner credential for it
        return call(setup + ["regen"] + arg + flag)
    if cmd == "agent" and act in ("list", "failures") and not arg:
        return run_admin(["admin", act], c)
    if cmd == "service" and act == "status":
        return call(setup + ["status"] + (["--full"] if "--full" in words else []))
    if cmd == "service" and act in ("start", "stop", "restart"):
        return call(setup + [act] + flag)
    if cmd == "check-walls" and not act:
        return call(setup + ["verify"])
    if cmd == "git" and act == "setup" and not arg:
        return call(setup + ["git-setup"] + flag)  # asks the questions itself (stdin stays the owner's terminal)
    if cmd == "git" and act == "status" and not arg:
        return call(setup + ["git-status"])
    if cmd == "project" and act in ("list", "add", "switch", "env"):
        # several projects, one active (setup/projects.py, root); it asks its own questions on this terminal
        return call([sys.executable, os.path.join(c["CODE"], "setup", "projects.py")] + words[1:] + flag)
    if cmd == "update" and not act:
        if not c.get("SRC"):
            print("board update needs the source folder: run once  sh <board folder>/setup/setup.sh update --yes  "
                  "(it records it)")
            return 2
        # the INSTALLED setup.sh (root-owned) reads the source folder; nothing from the agent-writable source
        # folder is ever run as root here, so the diff the owner reads is the true one
        rc = call(setup + ["update"] + flag, env=dict(os.environ, SRC=c["SRC"]))
        if rc == 0 and yes:
            rc = call(setup + ["restart", "--yes"])
        return rc
    print("unknown owner command: %s\n%s" % (" ".join(words), HINT))
    return 2


def main():
    c = conf()
    argv = owner_flag(sys.argv[1:])
    root = os.geteuid() == 0
    rc = owner_command(argv, c)
    if rc is not None:
        return rc
    if root and argv[:1] == ["admin"]:
        name = [x for x in argv[2:] if not x.startswith("-")][:1]
        if argv[1:2] == ["regen"] and name and name[0].lower() != "owner":
            return ask(["admin", "regen", name[0]], c, True)
        return run_admin(argv, c)
    return ask(argv, c, root and wants_owner(argv))


def ask(argv, c, as_owner):
    """One command to the board's service, with the owner credential when the owner gives it."""
    req = {"argv": argv, "env": {k: os.environ[k] for k in ("BOARD_VERBOSE",) if k in os.environ}}
    if as_owner:
        req["id"] = os.environ.get("BOARD_OWNER_ID") or getpass.getpass("Owner credential (input hidden): ")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    end = time.monotonic() + (15 if argv[:1] == ["wait"] else 0)
    while True:
        try:
            s.connect(os.path.join(c["RUN_DIR"], "board.sock"))
            break
        except OSError:
            if time.monotonic() < end:  # a restart takes a few seconds
                time.sleep(0.5)
                continue
            sys.stderr.write("board: the board service is not running. The owner starts it " + (
                "on the PC, in the DMAOS folder: docker compose restart dmaos\n" if image() else
                "in the Docker Desktop Exec tab: sh %s/setup/setup.sh start --yes\n" % c.get("CODE", "/opt/dmaos")))
            return 3
    try:
        s.sendall((json.dumps(req) + "\n").encode())
        req.pop("id", None)
        out = sys.stdout.buffer
        while True:
            head = recv_exact(s, 5)
            if head is None:
                sys.stderr.write("board: the service closed the connection\n")
                return 1
            kind, n = head[:1], struct.unpack(">I", head[1:])[0]
            body = recv_exact(s, n) or b""
            if kind == b"O":
                out.write(body)
                out.flush()
            elif kind == b"X":
                return int(body or b"1")
    except KeyboardInterrupt:
        return 130
    except OSError:
        sys.stderr.write("board: the service did not take the command. Too many at once? One user may have 6 running.\n")
        return 1
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main())
