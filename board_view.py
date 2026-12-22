#!/usr/bin/env python3
"""board_view - the dashboard's web server.  MIT License (see LICENSE).

With compose it runs alone in its own container, so it stays up when the board stops: it reads the data files the board
writes (board_web.publish) and knows nothing else. No board code, no database, no credential, no token; GET only. Once its
port is open it can open no other connection (setup/netguard.py), so nothing it shows can be sent anywhere.

  python3 board_view.py FOLDER [PORT]      FOLDER: state.json, diffs.json, diff-T1.json ...
"""
import json
import mimetypes
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
QUIET = 15.0  # seconds without news: the board writes at least every five
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
       "media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentBoard"
    folder = os.path.join(HERE, "dashboard")

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(data)

    def host_ok(self):
        """DNS-rebinding guard: only the loopback names (with or without a port) may address the dashboard."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            name, _, rest = host.partition("]")
            name, port = name + "]", rest[1:] if rest.startswith(":") else (rest and "x")
        else:
            name, _, port = host.partition(":")
        return name in ("localhost", "127.0.0.1", "[::1]") and (not port or port.isdigit())

    def do_GET(self):
        if not self.host_ok():
            return self._send(421, "misdirected request", "text/plain; charset=utf-8")
        path = unquote(urlparse(self.path).path)
        try:
            if path.startswith("/api/"):
                obj = self.data(path)
                return self._send(404 if obj is None else 200, json.dumps({"error": "not found"} if obj is None else obj),
                                  "application/json; charset=utf-8")
            return self.static(path)
        except Exception as e:  # keep serving; report the problem to the page
            self._send(500, json.dumps({"error": str(e)}), "application/json; charset=utf-8")

    def static(self, path):
        if path in ("/", ""):
            path = "/index.html"
        elif path == "/diffs":
            path = "/diffs.html"
        base = os.path.normpath(self.folder)
        full = os.path.normpath(os.path.join(base, path.lstrip("/")))
        if not full.startswith(base + os.sep) or not os.path.isfile(full):
            return self._send(404, "not found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def data(self, path):
        """From the board's files."""
        name = {"/api/state": "state.json", "/api/diffs": "diffs.json"}.get(path)
        task = re.fullmatch(r"/api/diff/(T[0-9]{1,6})", path)
        if not name and not task:
            return None
        try:
            with open(os.path.join(self.view, name or "diff-%s.json" % task.group(1)), encoding="utf-8") as f:
                obj, at = json.load(f), os.fstat(f.fileno()).st_mtime
        except FileNotFoundError:
            obj, at = {"task": task and task.group(1), "files": []} if task else {"tasks": [], "outside": []}, None
            if name == "state.json":
                obj = dict.fromkeys(("tasks", "agents", "events", "locks"), [])
                obj.update(counts={}, inactive_minutes=20, tz_minutes=0, tz_name="UTC")
        now = time.time()
        if name == "state.json":
            obj["board"] = {"alive": at is not None and now - at < QUIET, "seen": at}
        return dict(obj, now=now)


def main(view, port=4747):
    Handler.view = view
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # inside the container; compose opens it on this PC only
    sys.path.insert(0, HERE)
    import netguard
    netguard.lock()  # from here on: answers yes, connections of its own no
    print("dashboard: ready", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main(sys.argv[1], *map(int, sys.argv[2:3]))
