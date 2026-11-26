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

CONF = os.environ.get("DMAOS_CONF", "/etc/dmaos/board.env")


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
        sys.exit("board: %s is missing; the owner runs setup.sh install" % CONF)
    return c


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


def main():
    c = conf()
    argv = sys.argv[1:]
    root = os.geteuid() == 0
    if root and argv[:1] == ["admin"]:
        env = dict(os.environ, BOARD_DB=c["BOARD_DB"], BOARD_ROOT=c["PROJECT"], BOARD_OUT=c["BOARD_OUT"],
                   BOARD_ID_DIR=c["ID_DIR"], PYTHONDONTWRITEBYTECODE="1")
        for k in ("BOARD_HARDENED", "BOARD_PEER_USER", "BOARD_PRESENTED_ID", "BOARD_RUNNER"):
            env.pop(k, None)
        rc = subprocess.call([sys.executable, os.path.join(c["CODE"], "board.py")] + argv, env=env)
        # root may have created database side files; give them back to the service user
        subprocess.call(["chown", "-R", "boardsvc:boardsvc", os.path.dirname(c["BOARD_DB"])])
        return rc
    req = {"argv": argv, "env": {k: os.environ[k] for k in ("BOARD_VERBOSE",) if k in os.environ}}
    if root and wants_owner(argv):
        req["id"] = os.environ.get("BOARD_OWNER_ID") or getpass.getpass("Owner credential (input hidden): ")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(os.path.join(c["RUN_DIR"], "board.sock"))
    except OSError:
        sys.stderr.write("board: the board service is not running. The owner starts it in the Docker Desktop Exec "
                         "tab: sh %s/setup/setup.sh start\n" % c.get("CODE", "/opt/dmaos"))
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
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main())
