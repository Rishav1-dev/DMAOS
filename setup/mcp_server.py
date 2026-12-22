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
import queue
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time

PROTOCOL = "2025-06-18"
GRACE = 5  # seconds a waiting board command gets to end by itself once the session is gone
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
                                     "While you review, it runs in your own copy of the code under review instead. "
                                     "as (every tool): only for a subagent, its label (A1.1).",
     "inputSchema": schema({"command": S, "timeout": I}, ["command"])},
    {"name": "read_file", "description": "Read a text file (path relative to the project; offset = first line, 0-based).",
     "inputSchema": schema({"path": S, "offset": I, "limit": I}, ["path"])},
    {"name": "write_file", "description": "Write whole text files (folders are created): files=[{path, content}, ...]. "
                                          "Put every file of your task in one call.",
     "inputSchema": schema({"files": {"type": "array", "items": schema({"path": S, "content": S}, ["path", "content"])}},
                           ["files"])},
    {"name": "edit_file", "description": "Replace the one exact occurrence of old with new in a file.",
     "inputSchema": schema({"path": S, "old": S, "new": S}, ["path", "old", "new"])},
]
for _t in TOOLS:  # a subagent's label
    _t["inputSchema"]["properties"].setdefault("as", S)
for _t in TOOLS:  # Claude Code holds tool schemas back until an agent searches for them; these five are always needed
    _t["_meta"] = {"anthropic/alwaysLoad": True}


class ToolError(Exception):
    pass


# 2026-12-20: an agent and its subagents share this one server. Each has its own lane (the label it gives, "" for the
# agent itself): its calls run in order, and no lane ever waits for another one.
_lane = threading.local()
_out = threading.Lock()


def lane():
    return getattr(_lane, "name", "")


def label():
    return ["--as", lane()] if lane() else []


REST = {}  # 2026-12-17: what a lane's last cut output left out; board more shows it (nothing long is ever lost)


def cut(text):
    if len(text) <= CAP:
        REST[lane()] = ""
        return text
    REST[lane()] = text[CAP:]
    return text[:CAP] + "\n[output cut: %d more characters; board more shows the next part]" % (len(text) - CAP)


def more():
    if not REST.get(lane()):
        return "Nothing more: the last output was shown whole."
    return cut(REST[lane()])


_running = {}  # lane: the command it runs now


def run(argv, timeout, shell=False):
    p = subprocess.Popen(argv, shell=shell, cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    _running[lane()] = p
    try:
        out = p.communicate(timeout=timeout)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        p.kill()
        out = p.communicate()[0].decode("utf-8", "replace")
        raise ToolError(cut(out) + "\n[timed out after %g s]" % timeout)
    finally:
        _running.pop(lane(), None)
    return cut(out) + ("" if p.returncode == 0 else "\n[exit code %d]" % p.returncode)


def where(path):
    return path if os.path.isabs(path) else os.path.join(PROJECT, path)


_review = {}  # lane: what it reviews now: None = not asked yet, "" = nothing, else the module (or task)


def refresh_review():
    """Ask the board (review-status; it marks no news as seen). Only board commands start or end a review, so this
    runs once at the start and after every board call. If the board cannot answer, this stays unknown and is asked
    again next time; the shell then runs as agentN-run, which still cannot reach the board."""
    try:
        p = subprocess.run([BOARD, "review-status"] + label(), cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=60)
        m = re.search(r"^REVIEWING (\S+):", p.stdout.decode("utf-8", "replace"), re.M)
        _review[lane()] = m.group(1) if m else ("" if p.returncode == 0 else None)
    except (OSError, subprocess.SubprocessError):
        _review[lane()] = None
    return _review[lane()]


def reviewing():
    return _review[lane()] if _review.get(lane()) is not None else refresh_review()


# board commands that never start or end the caller's own review: no review-status call after them (~160 ms each)
READ_ONLY = {"status", "show", "brief", "diff", "help", "whoami", "inbox", "usage", "prompt", "handoff", "changes",
             "review-status", "review-shell", "verify", "log"}


def t_board(a):
    args = shlex.split(a["args"])
    if lane() and "--as" not in args and not any(x.startswith("--as=") for x in args):
        args += label()
    if args[:1] == ["more"]:  # the rest of the last cut output (kept by this server; not a board command)
        return more()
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


_answers, _asked = {}, [0]  # the helper's answers by number, for the lanes that wait for them
_turn = threading.Condition()


def hear_helper():
    """Reads the helper's answers; they come in any order, as the commands of several lanes run side by side."""
    while True:
        try:
            r = json.loads(_helper.readline())
        except (OSError, ValueError):
            r = None
        with _turn:
            _answers[r["n"] if r else "gone"] = r
            _turn.notify_all()
        if not r:
            return


def via_helper(command, timeout):
    global _helper
    r = None
    try:
        with _turn:
            if _helper is None:
                _helper = socket.socket(fileno=int(SHELL_FD)).makefile("rwb")
                threading.Thread(target=hear_helper, daemon=True).start()
            _asked[0] += 1
            n = _asked[0]
            _helper.write((json.dumps({"n": n, "command": command, "timeout": timeout}) + "\n").encode())
            _helper.flush()
            _turn.wait_for(lambda: n in _answers or "gone" in _answers)
            r = _answers.pop(n, None)
    except (OSError, ValueError):
        pass
    if not r:
        raise ToolError("the shell helper of this session is gone, so the command did not run (it never runs as "
                        "the agent itself). Start the session again: run claude again in the agent folder.")
    return r


def t_shell(a):
    timeout = min(max(int(a.get("timeout") or 120), 1), 3600)
    if reviewing():  # the reviewer's commands run only in its review copy, as the sandbox user
        out = run([BOARD, "review-shell"] + label() + ["--timeout", str(timeout), "--", a["command"]], timeout=timeout + 120)
        if "REFUSED: you are not reviewing" not in out:
            return out
        _review[lane()] = ""  # the review ended (a sweep reopened it): the normal shell again
    r = via_helper(a["command"], timeout) if SHELL_FD is not None else run_group(a["command"], timeout)
    if r["timeout"]:
        raise ToolError(cut(r["out"]) + "\n[timed out after %g s]" % timeout)
    return cut(r["out"]) + ("" if r["rc"] == 0 else "\n[exit code %d]" % r["rc"])


def shell_helper(fd):
    """The session's shell, as agentN-run: commands from the MCP server, side by side, until the session ends."""
    os.umask(0o002)
    sock = socket.socket(fileno=fd)
    asks, says = sock.makefile("rb"), sock.makefile("wb")
    one = threading.Lock()

    def work(line):
        n = None
        try:
            req = json.loads(line)
            n = req.get("n")
            r = run_group(str(req["command"]), min(max(int(req["timeout"]), 1), 3600))
        except (ValueError, KeyError, TypeError, OSError) as e:
            r = {"out": "shell helper: %s" % e, "rc": 1, "timeout": False}
        with one:
            says.write((json.dumps(dict(r, n=n)) + "\n").encode())
            says.flush()

    for line in asks:
        threading.Thread(target=work, args=(line,), daemon=True).start()


def t_read(a):
    with open(where(a["path"]), encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines(keepends=True)
    start = max(int(a.get("offset") or 0), 0)
    return cut("".join(lines[start:start + max(int(a.get("limit") or 2000), 1)]))


def t_write(a):
    no_edit_in_review()
    # Many files a call (2026-12-18): with one file a call, agents wrote 1.4 files a step, against 5.1 through the shell.
    files = a["files"] if "files" in a else [a]  # one path and content still works
    if isinstance(files, str):
        files = json.loads(files)
    if not isinstance(files, list) or not files:
        raise ToolError("give files=[{path, content}, ...]")
    todo = [(where(f["path"]), str(f["content"]), f["path"]) for f in files]  # a bad entry stops the call before any write
    for path, content, _ in todo:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    return "wrote %d file%s: %s" % (len(todo), "" if len(todo) == 1 else "s",
                                    ", ".join("%s (%d characters)" % (name, len(c)) for _, c, name in todo))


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


def shaped(name, args):
    """The call in the tool's own shape. An agent that has not seen the schema guesses it: {"args": "{path, content}"}
    was refused in bench run 11 and 48,000 characters were written a second time (126 s)."""
    need = next(t["inputSchema"]["required"] for t in TOOLS if t["name"] == name)
    known = need + (["path", "content"] if name == "write_file" else [])
    if not isinstance(args, dict) or len(args) != 1 or set(args) & set(known):
        return args
    v = next(iter(args.values()))
    if isinstance(v, str) and v.lstrip()[:1] == "{":
        try:
            v = json.loads(v)
        except ValueError:
            pass
    if isinstance(v, dict):
        return v
    return {need[0]: v} if len(need) == 1 else args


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
        return {"content": [{"type": "text", "text": fn(shaped(name, args))}], "isError": False}
    except ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except KeyError as e:
        need = "files=[{path, content}, ...]" if name == "write_file" else ", ".join(
            next(t["inputSchema"]["required"] for t in TOOLS if t["name"] == name))
        return {"content": [{"type": "text", "text": "%s needs: %s (missing: %s)" % (name, need, e)}], "isError": True}
    except (OSError, ValueError) as e:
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


def respond(req):
    try:
        out = {"jsonrpc": "2.0", "id": req["id"], "result": answer(req)}
    except LookupError as e:
        out = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32601, "message": "unknown method %s" % e}}
    except Exception as e:  # one bad call never ends the session
        out = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32603, "message": str(e)[:300]}}
    with _out:
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


LABEL = re.compile(r"--as[= ]+([A-Za-z]+\d*(?:\.\d+)+)(?![\w.])")
_lanes = {}    # lane: its queue of calls
_waits = []    # one entry of its lane for each board command that may wait for long, from its arrival on


def lane_of(req):
    """-> (lane, does it wait). A subagent names itself in every board call; a call without a label that comes while the
    agent itself waits can only be a subagent's, so it gets a lane of its own."""
    p = req.get("params") if req.get("method") == "tools/call" else None
    args = (p or {}).get("arguments")
    args = args if isinstance(args, dict) else {}
    name = str(args.pop("as", "") or "")
    name = name if re.fullmatch(r"[A-Za-z]+\d*(\.\d+)+", name) else ""
    if (p or {}).get("name") == "board":
        text = str(args.get("args") or "")
        m = LABEL.search(text)
        return (m.group(1) if m else name), bool(re.match(r"\s*wait\b", text) or re.search(r"(^|\s)--wait\b", text))
    if name:
        return name, False
    return (None if "" in _waits and p else ""), False


def drain(name, q):
    _lane.name = name
    while True:
        req, waits = q.get()
        try:
            respond(req)
        finally:
            if waits:
                _waits.remove(name)
            q.task_done()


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
            if not isinstance(req, dict):
                req = {"id": None, "method": "?"}
            if "id" not in req:  # a notification: no answer
                continue
            name, waits = lane_of(req)
            if name is None:
                threading.Thread(target=respond, args=(req,), daemon=True).start()
                continue
            if name not in _lanes:
                _lanes[name] = queue.Queue()
                threading.Thread(target=drain, args=(name, _lanes[name]), daemon=True).start()
            if waits:
                _waits.append(name)
            _lanes[name].put((req, waits))
            continue
        with _out:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    # the session closed its side: finish what it asked for, but nobody is left to wait for work. A server that went on
    # waiting kept the agent's place taken for minutes (2026-12-20).
    end = time.time() + GRACE
    while _waits and time.time() < end:
        time.sleep(0.1)
    for name in set(_waits):
        p = _running.get(name)
        if p:
            p.terminate()
    for q in list(_lanes.values()):
        q.join()


if __name__ == "__main__":
    main()
