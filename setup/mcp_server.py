#!/usr/bin/env python3
"""mcp_server - the tools a DMAOS agent gets, as an MCP server over stdio (JSON-RPC 2.0).  MIT License.

dmaos-connect starts it as the agent's own Linux user, so every tool runs with that user's rights only: the board
learns who is calling from the kernel, and the OS permissions are the walls. The AI tool that connects (for example
Claude Code) signs in by itself; this server never sees, stores or passes any sign-in or account data, and never
calls a model. Standard library only.

Tools: board (the board command), shell (a command in the project folder), read_file, write_file, edit_file.
"""
import json
import os
import shlex
import subprocess
import sys

PROTOCOL = "2025-06-18"
CAP = 30000  # characters of tool output; more is cut with a note
BOARD = os.environ.get("DMAOS_BOARD_CMD", "/usr/local/bin/board")
PROJECT = os.environ.get("DMAOS_PROJECT") or os.getcwd()


def schema(props, required):
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S = {"type": "string"}
I = {"type": "integer"}
TOOLS = [
    {"name": "board", "description": "Run a board command, e.g. args='wait' or 'submit TA1 --how \"...\" --result \"...\"'.",
     "inputSchema": schema({"args": S}, ["args"])},
    {"name": "shell", "description": "Run a shell command in the project folder (timeout in seconds, default 120).",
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


def t_board(a):
    return run([BOARD] + shlex.split(a["args"]), timeout=None)  # board wait returns by itself


def t_shell(a):
    return run(a["command"], timeout=min(max(int(a.get("timeout") or 120), 1), 3600), shell=True)


def t_read(a):
    with open(where(a["path"]), encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines(keepends=True)
    start = max(int(a.get("offset") or 0), 0)
    return cut("".join(lines[start:start + max(int(a.get("limit") or 2000), 1)]))


def t_write(a):
    path = where(a["path"])
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(a["content"])
    return "wrote %d characters to %s" % (len(a["content"]), a["path"])


def t_edit(a):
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
