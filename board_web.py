"""board_web - dashboard data and local web server.  MIT License (see LICENSE).

`board serve` serves the pages in dashboard/ plus a read-only JSON API (GET only: the browser can never change the
board). The same data is also written to dashboard/data/*.js after every board command, so the pages also work when
opened straight from disk (file://) without any server.
"""
import json
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import board_again
import board_audit
import board_view

core = None   # set by board_extra: the running board module
extra = None  # set by board_extra: board_extra itself


def dash_dir():
    return os.path.join(core.HERE, "dashboard")


def data_dir():
    return os.path.join(core.OUT_DIR, "dashboard", "data")


def parent_of(name):
    return name.rsplit(".", 1)[0] if "." in name else None


def clock_info():
    off = core.TZ.utcoffset(None)
    return {"tz_minutes": int(off.total_seconds() // 60) if off else 0, "tz_name": core.TZ_NAME}


def meltdown_state():
    """The board's lock (setup/meltdown.py writes it next to the database), or None."""
    try:
        with open(os.path.join(os.path.dirname(core.DB_PATH), "meltdown.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def state_dict(con):
    now = time.time()
    limit = extra.INACTIVE_MINUTES * 60
    tasks = core.all_tasks(con)
    seen = core.seen_map(con)
    stats = {r["task"]: r for r in con.execute(
        "SELECT task, COUNT(*) n, COALESCE(SUM(added),0) a, COALESCE(SUM(removed),0) r FROM diffs "
        "WHERE path != '' AND kind != 'undeclared' GROUP BY task")}
    out_tasks, activity = [], {}
    for t in sorted(tasks.values(), key=lambda x: x["n"]):
        last = None
        if t["status"] == "claimed":
            last, _ = extra.task_activity(t, seen)
            activity[t["owner"]] = last
        s = stats.get(t["id"])
        out_tasks.append({
            "id": t["id"], "title": t["title"], "status": t["status"], "state": core.state_of(t, tasks),
            "needs": core.jl(t["needs"]), "needs_open": core.unmet(t, tasks),
            "blocks": [x["id"] for x in core.dependants(t["id"], tasks)], "again": board_again.text(t),
            "files": core.jl(t["files"]), "changed": core.jl(t["changed"]),
            "owner": t["owner"], "reviewer": t["reviewer"], "prev_owner": t["prev_owner"],
            "partial": core.jl(t["partial"]), "note": t["note"] or "", "result": t["result"] or "",
            "how": t["how"] or "", "claimed_at": t["claimed_at"], "stage_at": t["stage_at"],
            "done_at": t["done_at"], "incomplete_at": t["incomplete_at"], "last_activity": last,
            "diff": {"files": s["n"], "added": s["a"], "removed": s["r"]} if s else None,
        })
    names = set(seen)
    for t in tasks.values():
        names.update(n for n in (t["owner"], t["reviewer"], t["prev_owner"]) if n)
    names.discard("owner")
    agents = []
    for n in sorted(names):
        act = core.active_task(tasks, n)
        last = seen.get(n)
        if act is None:
            status = "idle" if last and now - last < 1800 else "away"
        elif act["status"] == "claimed":
            status = "stuck" if now - activity.get(n, last or now) > limit else "working"
        elif act["status"] == "testing":
            status = "testing"
        else:
            status = "pushing"
        agents.append({"name": n, "parent": parent_of(n), "status": status, "last_seen": last,
                       "task": act["id"] if act else None, "task_title": act["title"] if act else None})
    events = [{"id": e["id"], "ts": e["ts"], "actor": e["actor"], "kind": e["kind"], "task": e["task"],
               "text": core.event_core(e, tasks)}
              for e in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 40")]
    locks = [{"name": l["name"], "holder": l["holder"], "since": l["ts"], "until": l["until"]}
             for l in core.live_locks(con)]
    counts = {}
    for t in out_tasks:
        counts[t["state"]] = counts.get(t["state"], 0) + 1
    out = {"now": now, "inactive_minutes": extra.INACTIVE_MINUTES, "tasks": out_tasks, "agents": agents,
           "events": events, "locks": locks, "counts": counts}
    if os.environ.get("BOARD_PROJECT_NAME"):  # several projects: which one this board is
        out["project"] = os.environ["BOARD_PROJECT_NAME"]
    out.update(clock_info())
    return out


def diffs_index(con):
    tasks = core.all_tasks(con)
    files = {}
    for r in con.execute("SELECT task, path, kind, added, removed, stage, at FROM diffs WHERE path != '' "
                         "ORDER BY task, path"):
        files.setdefault(r["task"], []).append(dict(r))
    declared = extra.declared_anywhere(con)
    outside = {}
    out = []
    for t in sorted(tasks.values(), key=lambda x: x["n"]):
        fl = files.get(t["id"], [])
        for f in fl:  # a change no task declared: listed apart, never under a task
            if f["kind"] == "undeclared" and f["path"] not in declared:
                o = outside.setdefault(f["path"], {"path": f["path"], "at": f["at"], "while": []})
                o["at"] = max(o["at"], f["at"])
                o["while"].append(t["id"])
        real = [f for f in fl if f["kind"] != "undeclared"]  # each task shows only its own files
        out.append({"id": t["id"], "title": t["title"], "state": core.state_of(t, tasks),
                    "owner": t["owner"] or t["prev_owner"], "files": real,
                    "added": sum(f["added"] for f in real), "removed": sum(f["removed"] for f in real)})
    res = {"now": time.time(), "tasks": out, "outside": sorted(outside.values(), key=lambda o: -o["at"])}
    res.update(clock_info())
    return res


def diff_task(con, tid):
    rows = con.execute("SELECT path, kind, added, removed, diff, stage, at FROM diffs WHERE task=? AND path != '' "
                       "AND kind != 'undeclared' ORDER BY path", (tid,)).fetchall()
    return {"task": tid, "files": [dict(r) for r in rows]}


# -------------------------------------------------------- static data files

def write_js(path, key, obj):
    text = "window.__BOARD__ = window.__BOARD__ || {};\nwindow.__BOARD__[%s] = %s;\n" % (
        json.dumps(key), json.dumps(obj, separators=(",", ":")))
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except OSError:
        pass
    core.write_atomic(path, text)


def write_static(con):
    d = data_dir()
    os.makedirs(d, exist_ok=True)
    write_js(os.path.join(d, "state.js"), "state", state_dict(con))
    idx = diffs_index(con)
    write_js(os.path.join(d, "diffs.js"), "diffs", idx)
    for t in idx["tasks"]:
        if t["files"]:
            write_js(os.path.join(d, "diff-%s.js" % t["id"]), "diff:" + t["id"], diff_task(con, t["id"]))


# ------------------------------------------------------------------- server

class Handler(board_view.Handler):
    folder = property(lambda self: dash_dir())

    def data(self, path):
        con = core.connect()
        try:
            if path == "/api/state":
                # only here: the written copy can be read by agents
                return dict(state_dict(con), meltdown=meltdown_state(), audit=board_audit.view(con))
            if path == "/api/diffs":
                return diffs_index(con)
            if path.startswith("/api/diff/"):
                return diff_task(con, core.norm_id(path[len("/api/diff/"):]))
        finally:
            con.close()


def chores():
    """Every half minute, with or without a port: give up what was left behind, write the log and the pages' data."""
    while True:
        time.sleep(30)
        try:
            con = core.connect()
            extra.sweep(con, None)
            core.flush_log()
            write_static(con)
            con.close()
        except Exception as e:
            print("(background sweep failed: %s)" % e, file=sys.stderr)


def publish(folder):
    """board serve --view: no port here. The pages' data goes to a folder that the dashboard's own container reads
    (board_view.py): what it shows is all it gets."""
    threading.Thread(target=chores, daemon=True).start()
    threading.Thread(target=board_audit.checker, daemon=True).start()
    con, seen, last, diffs = None, None, 0.0, {}
    for name in os.listdir(folder):  # another project's, from before a switch
        if name.startswith("diff"):
            os.unlink(os.path.join(folder, name))
    print("Writing the dashboard's data to %s. Ctrl+C stops it." % folder)
    sys.stdout.flush()

    def put(name, obj):
        core.write_atomic(os.path.join(folder, name), json.dumps(obj, separators=(",", ":")))
    while True:
        try:
            con = con or core.connect()
            lock = meltdown_state()
            now = (con.execute("PRAGMA data_version").fetchone()[0], lock, board_audit.changed())
            if now != seen or time.time() - last >= 5:  # a change at once; else a sign of life
                put("state.json", dict(state_dict(con), meltdown=lock, audit=board_audit.view(con)))
                if now != seen:
                    idx = diffs_index(con)
                    put("diffs.json", idx)
                    for t in idx["tasks"]:
                        if t["files"] and diffs.get(t["id"]) != t["files"]:
                            put("diff-%s.json" % t["id"], diff_task(con, t["id"]))
                            diffs[t["id"]] = t["files"]
                seen, last = now, time.time()
        except Exception as e:
            print("(dashboard data not written: %s)" % e, file=sys.stderr)
            con = None
        time.sleep(1)


def serve(host, port):
    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError as e:
        raise core.Refuse("cannot listen on %s:%d (%s)" % (host, port, e))

    threading.Thread(target=chores, daemon=True).start()
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    print("Dashboard running: http://%s:%d  (Board)  and  http://%s:%d/diffs  (Diffs).  Ctrl+C stops it."
          % (shown, port, shown, port))
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
