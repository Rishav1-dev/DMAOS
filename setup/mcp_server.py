#!/usr/bin/env python3
"""mcp_server - the tools a DMAOS agent gets, as an MCP server over stdio (JSON-RPC 2.0).  MIT License.

dmaos-connect starts it as the agent's own Linux user, so every tool runs with that user's rights only: the board
learns who is calling from the kernel, and the OS permissions are the walls. The AI tool that connects (for example
Claude Code) signs in by itself; this server never sees, stores or passes any sign-in or account data, and never
calls a model. Standard library only.

Tools: board (the board command), shell (a command in the project folder), read_file, write_file, edit_file.

The shell never runs as the agent itself. Board identity is the Linux user, so code running as agentN could act as
that agent on the board (pass, approve, push), and project code is written by other agents. dmaos-connect therefore
starts a second copy of this file, "--shell-helper FD", as agentN-run: a user that can write the project but is not
in boardusers, so it cannot reach the board socket. The shell tool hands every command to that helper over a private
socket pair. If the helper is gone the tool fails; it never falls back to running a command as the agent.

During a review (R9) the reviewer runs code only in its own copy of the code under review: the shell tool goes to
`board review-shell`, which the board runs as the sandbox user in that copy, and write_file/edit_file are refused.
The board removes the copy at pass or fail; the next review starts from a fresh one.
"""
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys

PROTOCOL = "2025-06-18"
CAP = 30000  # characters of tool output; more is cut with a note
BOARD = os.environ.get("DMAOS_BOARD_CMD", "/usr/local/bin/board")
PROJECT = os.environ.get("DMAOS_PROJECT") or os.getcwd()
SHELL_FD = os.environ.get("DMAOS_SHELL_FD")  # set by dmaos-connect: the socket to this session's shell helper
_helper = None


def schema(props, required):
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S = {"type": "string"}
I = {"type": "integer"}
TOOLS = [
    {"name": "board", "description": "Run a board command, e.g. args='wait' or 'submit TA1 --how \"...\" --result \"...\"'.",
     "inputSchema": schema({"args": S}, ["args"])},
    {"name": "shell", "description": "Run a shell command in the project folder (timeout in seconds, default 120). "
                                     "While you review, it runs in your own copy of the code under review instead.",
     "inputSchema": schema({"command": S, "timeout": I}, ["command"])},
    {"name": "read_file", "description": "Read a text file (path relative to the project; offset = first line, 0-based).",
     "inputSchema": schema({"path": S, "offset": I, "limit": I}, ["path"])},
    {"name": "write_file", "description": "Write a whole text file (folders are created).",
     "inputSchema": schema({"path": S, "content": S}, ["path", "content"])},
    {"name": "edit_file", "description": "Replace the one exact occurrence of old with new in a file.",
     "inputSchema": schema({"path": S, "old": S, "new": S}, ["path", "old", "new"])},
]


class ToolError(Exception):
    pass


def cut(text):
    if len(text) <= CAP:
        return text
    return text[:CAP] + "\n[output cut: %d more characters; ask for less]" % (len(text) - CAP)


def run(argv, timeout, shell=False):
    try:
        p = subprocess.run(argv, shell=shell, cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.output or b"").decode("utf-8", "replace")
        raise ToolError(cut(out) + "\n[timed out after %g s]" % timeout)
    out = p.stdout.decode("utf-8", "replace")
    return cut(out) + ("" if p.returncode == 0 else "\n[exit code %d]" % p.returncode)


def where(path):
    return path if os.path.isabs(path) else os.path.join(PROJECT, path)


_review = [None]  # what this agent reviews now: None = not asked yet, "" = nothing, else the module (or task)


def refresh_review():
    """Ask the board (review-status; it marks no news as seen). Only board commands start or end a review, so this
    runs once at the start and after every board call. If the board cannot answer, this stays unknown and is asked
    again next time; the shell then runs as agentN-run, which still cannot reach the board."""
    try:
        p = subprocess.run([BOARD, "review-status"], cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=60)
        m = re.search(r"^REVIEWING (\S+):", p.stdout.decode("utf-8", "replace"), re.M)
        _review[0] = m.group(1) if m else ("" if p.returncode == 0 else None)
    except (OSError, subprocess.SubprocessError):
        _review[0] = None
    return _review[0]


def reviewing():
    return _review[0] if _review[0] is not None else refresh_review()


# board commands that never start or end the caller's own review: no review-status call after them (~160 ms each)
READ_ONLY = {"status", "show", "brief", "diff", "help", "whoami", "inbox", "usage", "prompt", "handoff", "changes",
             "review-status", "review-shell", "verify", "log"}


def t_board(a):
    args = shlex.split(a["args"])
    try:
        return run([BOARD] + args, timeout=None)  # board wait returns by itself
    finally:
        if not args or args[0] not in READ_ONLY:
            refresh_review()


def no_edit_in_review():
    name = reviewing() and refresh_review()  # asked again before refusing: the review may have ended meanwhile
    if name:
        raise ToolError("you are reviewing %s: the project is read-only for you until you pass or fail it. To try a "
                        "change, make it with the shell tool: during a review it runs in your own copy of the code "
                        "under review, and nothing there reaches the project." % name)


def run_group(command, timeout):
    """One shell command in its own process group: a timeout kills the whole group, background jobs too."""
    p = subprocess.Popen(command, shell=True, cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return {"out": out.decode("utf-8", "replace"), "rc": p.returncode, "timeout": False}
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        out, _ = p.communicate()
        return {"out": (out or b"").decode("utf-8", "replace"), "rc": None, "timeout": True}


def via_helper(command, timeout):
    global _helper
    try:
        if _helper is None:
            _helper = socket.socket(fileno=int(SHELL_FD)).makefile("rwb")
        _helper.write((json.dumps({"command": command, "timeout": timeout}) + "\n").encode())
        _helper.flush()
        line = _helper.readline()
    except (OSError, ValueError):
        line = b""
    if not line:
        raise ToolError("the shell helper of this session is gone, so the command did not run (it never runs as "
                        "the agent itself). Start the session again: run claude again in the agent folder.")
    return json.loads(line)


def t_shell(a):
    timeout = min(max(int(a.get("timeout") or 120), 1), 3600)
    if reviewing():  # R9: the reviewer's commands run only in its review copy, as the sandbox user
        out = run([BOARD, "review-shell", "--timeout", str(timeout), "--", a["command"]], timeout=timeout + 120)
        if "REFUSED: you are not reviewing" not in out:
            return out
        _review[0] = ""  # the review ended (a sweep reopened it): the normal shell again
    r = via_helper(a["command"], timeout) if SHELL_FD is not None else run_group(a["command"], timeout)
    if r["timeout"]:
        raise ToolError(cut(r["out"]) + "\n[timed out after %g s]" % timeout)
    return cut(r["out"]) + ("" if r["rc"] == 0 else "\n[exit code %d]" % r["rc"])


def shell_helper(fd):
    """The session's shell, as agentN-run: one command at a time from the MCP server, until the session ends."""
    os.umask(0o002)
    conn = socket.socket(fileno=fd).makefile("rwb")
    for line in conn:
        try:
            req = json.loads(line)
            r = run_group(str(req["command"]), min(max(int(req["timeout"]), 1), 3600))
        except (ValueError, KeyError, TypeError, OSError) as e:
            r = {"out": "shell helper: %s" % e, "rc": 1, "timeout": False}
        conn.write((json.dumps(r) + "\n").encode())
        conn.flush()


def t_read(a):
    with open(where(a["path"]), encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines(keepends=True)
    start = max(int(a.get("offset") or 0), 0)
    return cut("".join(lines[start:start + max(int(a.get("limit") or 2000), 1)]))


def t_write(a):
    no_edit_in_review()
    path = where(a["path"])
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(a["content"])
    return "wrote %d characters to %s" % (len(a["content"]), a["path"])


def t_edit(a):
    no_edit_in_review()
    path = where(a["path"])
    with open(path, encoding="utf-8") as f:
        text = f.read()
    n = text.count(a["old"]) if a["old"] else 0
    if n != 1:
        raise ToolError("old text found %d times in %s; it must be found exactly once (give more context)" % (n, a["path"]))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.replace(a["old"], a["new"], 1))
    return "edited %s" % a["path"]


HANDLERS = {"board": t_board, "shell": t_shell, "read_file": t_read, "write_file": t_write, "edit_file": t_edit}


def instructions():
    try:
        p = subprocess.run([BOARD, "prompt"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=30)
        text = p.stdout.decode("utf-8", "replace").strip()
        if p.returncode == 0 and text:
            return text
    except (OSError, subprocess.SubprocessError):
        pass
    return "You are a worker agent on a shared project. Use the board tool for everything; start with: board wait."


def call(params):
    name, args = params.get("name"), params.get("arguments") or {}
    fn = HANDLERS.get(name)
    if not fn:
        return {"content": [{"type": "text", "text": "unknown tool: %s" % name}], "isError": True}
    try:
        return {"content": [{"type": "text", "text": fn(args)}], "isError": False}
    except ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except (OSError, KeyError, ValueError) as e:
        return {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}


def answer(req):
    m, params = req.get("method"), req.get("params") or {}
    if m == "initialize":
        return {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                "capabilities": {"tools": {}}, "serverInfo": {"name": "dmaos", "version": "1"},
                "instructions": instructions()}
    if m == "ping":
        return {}
    if m == "tools/list":
        return {"tools": TOOLS}
    if m == "tools/call":
        return call(params)
    raise LookupError(m)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--shell-helper":
        return shell_helper(int(sys.argv[2]))
    os.umask(0o002)  # files and folders an agent makes are group-writable: the other agents of the project can edit
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if "id" not in req:  # a notification: no answer
                continue
            try:
                out = {"jsonrpc": "2.0", "id": req["id"], "result": answer(req)}
            except LookupError as e:
                out = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32601, "message": "unknown method %s" % e}}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
