"""board_switch - the board's side of project switching.  MIT License (see LICENSE).

pause/resume of one project's database (run by root through `board admin pause|resume`, which the owner's
`board project switch` calls), and the one-line notice agents get on their next command. No new agent command and
no extra agent turn: the notice rides on whatever the agent runs next, `board wait` does the hand-over.
"""
import json
import os
import time

core = None  # board.py, set by board_v3.register


def setting(con, key):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None


def held(con):
    """agent -> the task ids it holds (claimed, or under its review)."""
    out = {}
    for r in con.execute("SELECT id, owner, reviewer, status FROM tasks WHERE status IN ('claimed','testing') ORDER BY n"):
        who = r["owner"] if r["status"] == "claimed" else r["reviewer"]
        if who:
            out.setdefault(who.split(".")[0], []).append(r["id"])
    return out


def pause(con, to):
    with core.tx(con):
        if setting(con, "paused_at") is None:
            con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('paused_at', ?)", (str(time.time()),))
        core.add_event(con, "owner", "project_paused", "", to=to)
    return held(con)


def resume(con):
    """Move every running timer forward by the paused time, so a pause never counts as inactivity. -> seconds."""
    at = setting(con, "paused_at")
    if at is None:
        return 0.0
    shift = max(0.0, time.time() - float(at))
    with core.tx(con):
        con.execute("UPDATE tasks SET claimed_at = claimed_at + ? WHERE claimed_at IS NOT NULL", (shift,))
        con.execute("UPDATE tasks SET stage_at = stage_at + ? WHERE stage_at IS NOT NULL", (shift,))
        con.execute("UPDATE agents SET last_seen = last_seen + ? WHERE last_seen IS NOT NULL", (shift,))
        con.execute("UPDATE locks SET ts = ts + ?, until = until + ?", (shift, shift))
        con.execute("DELETE FROM settings WHERE key='paused_at'")
        core.add_event(con, "owner", "project_resumed", "", shift=round(shift))
    return shift


def hm(seconds):
    m = int(seconds // 60)
    return "%d:%02d" % (m // 60, m % 60)


def cmd_pause(con, a, me):
    print(json.dumps(pause(con, getattr(a, "to", "") or ""), sort_keys=True))


def cmd_resume(con, a, me):
    shift = resume(con)
    print("moved every timer forward by %s (h:mm)" % hm(shift) if shift else "this project was not paused: nothing to move")


def notice(con, me):
    """The switch notice for an agent, once per switch."""
    path = os.environ.get("BOARD_SWITCH_NOTICE", "")
    if not me or me == "owner" or not path:
        return []
    try:
        with open(path, encoding="utf-8") as f:
            n = json.load(f)
    except (OSError, ValueError):
        return []
    at = str(n.get("at", ""))
    agent = me.split(".")[0]
    key = "switch_seen_%s" % me
    if not at or setting(con, key) == at:
        return []
    with core.tx(con):
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (key, at))
    mine = (n.get("held") or {}).get(agent) or []
    if mine:
        return ["The owner switched to project %s. Your work on %s (%s) is saved; it continues when the owner switches "
                "back." % (n.get("to"), n.get("from"), ", ".join(mine))]
    return ["The owner switched to project %s. Run board wait for work there." % n.get("to")]


def install(extra):
    """Hook into every command: a paused board never sweeps (its clock stops), and the agent's notice is printed
    first, before the news, in the output of whatever command the agent runs (no extra turn)."""
    orig_sweep, orig_pings = extra.sweep, core.collect_pings

    def sweep(con, me):
        if setting(con, "paused_at") is not None:
            return []
        return orig_sweep(con, me)

    def collect_pings(con, me):
        for line in notice(con, me):
            print(line)
        return orig_pings(con, me)
    extra.sweep, core.collect_pings = sweep, collect_pings
