"""board_status - compact output: the rewrite rules for agent-facing output (BOARD_VERBOSE=1 switches them off) and the
status screens.
MIT License (see LICENSE).
"""

import os
import re
import sys
import time
import board_again
import board_early
import board_git
import board_review
from board_who import COMPACT, FULL_STATUS, HARDENED, IMPLICIT, explicit_as, trunc

core = None      # the running board module (board.py), set by board_v3.connect


# ============================================================== step 4: compact output

def _R(pattern, repl):
    return re.compile(pattern), repl


# Phrases cut out of any line (they only repeat what the agent already knows).
SUBS = [
    _R(r" --as owner\b", " --owner"),  # the owner's one flag (--as owner still works)
    _R(r" It is taken - do not start it\.", ""),
    _R(r" Nothing else is free right now\.", ""),
    _R(r" The other agents? hears? about it on their next board command\.", ""),
]
# Whole-line rewrites. A replacement of None drops the line.
RULES = [
    _R(r"^== NEW SINCE YOUR LAST CHECK ==$", "NEWS:"),
    _R(r"^  \[\d\d:\d\d\] (.*)$", r"  \1"),
    _R(r"^  The other agents? hears? about it on their next board command\.$", None),
    _R(r"^  You are free now: board next.*$", None),
    _R(r"^  Next: board next --as \S+$", None),
    _R(r'^CLAIMED (T[A-Z]*\d+) "(.*)" for \S+\.$', r'Claimed \1 "\2".'),
    _R(r"^  Files held by you: (.*)$", r"  Files: \1"),
    _R(r"^  Waiting for you: (.*)$", r"  Unblocks: \1"),
    _R(r"^  When finished: board done (T[A-Z]*\d+) .*$", r'  Finish: board submit \1 --how "..." --result "..."'),
    _R(r"^SUBMITTED (T[A-Z]*\d+) \(.*\) for testing\.\s*$", r"Submitted \1 for testing."),
    _R(r"^  Do not edit these files while they are being tested: (.*)$", r"  Hands off until the verdict: \1"),
    _R(r"^  Their result note: (.*)$", r"  Result: \1"),
    _R(r"^  How to test: (.*)$", r"  How: \1"),
    _R(r"^  Read and run only\. Do NOT edit these files\.$", "  Read and run only; do not edit."),
    _R(r'^  Then:  board pass (T[A-Z]*\d+) --as \S+\s+or\s+board fail \S+ --as \S+ --reason .*$',
       r'  Then: board pass \1  or  board fail \1 --reason "..."'),
    _R(r"^FAILED (T[A-Z]*\d+)\. It is back in the queue.*$", r"Failed \1: back to its author with your reason."),
    _R(r"^LOCKED '(\w+)' for \S+ \((.*?)\)\..*$", r"Locked \1 (\2)."),
    _R(r"^READY FOR YOU, best first.*$", "READY (best first):"),
    _R(r"^Take one:  board claim (T[A-Z]*\d+) --as \S+\s+\(or just:.*$", r"Take one: board claim \1"),
    _R(r"^alive: \S+\. Board commands and file changes both count.*$", "alive (a task is reopened after quiet minutes)"),
    _R(r'^REFUSED: (T[A-Z]*\d+) must be tested by the other agent before it is pushed: .*$',
       r'REFUSED: \1 needs another agent\'s test first: board submit \1 --how "..." --result "..."   (no files held: board done \1 --no-review)'),
]


def apply_rules(line):
    for rx, rep in SUBS:
        line = rx.sub(rep, line)
    for rx, rep in RULES:
        if rx.match(line):
            return None if rep is None else rx.sub(rep, line)
    if IMPLICIT[0] and "board " in line:
        line = re.sub(r" --as (?!owner\b)[A-Za-z0-9]+\b(?!\.\d)", "", line)  # what the OWNER must type keeps --as owner
    return line


class Filter:
    """Rewrites board output line by line so agents read fewer characters. Counts happen after it."""

    def __init__(self, stream):
        self.stream, self.buf, self.blank = stream, "", True

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self._emit(line)
        return len(s)

    def _emit(self, line):
        out = apply_rules(line)
        if out is None:
            return
        if not out.strip():
            if self.blank:
                return
            self.blank = True
        else:
            self.blank = False
        self.stream.write(out + "\n")

    def flush(self):
        if self.buf:
            rest, self.buf = self.buf, ""
            self._emit(rest)
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def install_filter():
    if not COMPACT or (len(sys.argv) > 1 and sys.argv[1] in ("watch", "serve", "guard-commit", "admin")):
        return
    if "--json" in sys.argv:
        return
    IMPLICIT[0] = (bool(os.environ.get("BOARD_AGENT")) or HARDENED) and not explicit_as()
    sys.stdout = Filter(sys.stdout)


def short_ago(ts):
    if not ts:
        return ""
    s = int(time.time() - ts)
    return "now" if s < 60 else "%dm" % (s // 60) if s < 3600 else "%dh" % (s // 3600) if s < 86400 else "%dd" % (s // 86400)


def holder_text(t, seen):
    st = t["status"]
    if st == "claimed":
        last = max(seen.get(t["owner"]) or 0, t["claimed_at"] or 0)
        quiet = " QUIET %s" % short_ago(last) if time.time() - last > core.SILENT_MINUTES * 60 else ""
        return " (%s %s%s)" % (t["owner"], short_ago(t["claimed_at"]), quiet)
    if st == "review":
        return " (%s wrote it; waits for a test)" % t["owner"]
    if st == "testing":
        return " (%s tests it)" % t["reviewer"]
    if st == "passed":
        return " (its push waits)" if board_git.enabled() else " (%s must push)" % t["reviewer"]
    if st == "written":
        return " (%s wrote it)" % t["owner"]
    if st == "incomplete":
        return " (left by %s)" % (t["prev_owner"] or "?")
    return ""


def render_status_compact(con):
    tasks = core.all_tasks(con)
    if not tasks or FULL_STATUS[0]:
        return render_status_full(con)
    seen = core.seen_map(con)
    counts = {}
    for t in tasks.values():
        s = core.state_of(t, tasks)
        counts[s] = counts.get(s, 0) + 1
    states = [s for s in core.RANK if counts.get(s) and s != "DONE"]
    lines = ["BOARD %s | %s" % (core.clock(time.time()), ", ".join("%d %s" % (counts[s], s.lower()) for s in states) or "all done")]
    live = [t for t in core.sorted_tasks(tasks) if t["status"] != "done"]
    for t in live[:14]:
        un = core.unmet(t, tasks)
        lines.append('%s %s%s%s "%s"' % (t["id"], core.state_of(t, tasks), holder_text(t, seen) + board_early.flag(con, t, tasks) + ("; " + board_again.text(t) if t["again"] else ""),
                                         (" needs " + ",".join(un)) if un else "", trunc(t["title"], 34)))
    if len(live) > 14:
        lines.append("+%d more (board status --full)" % (len(live) - 14))
    if counts.get("DONE"):
        lines.append("+%d done" % counts["DONE"])
        for t in core.sorted_tasks(tasks):
            if t["status"] == "done" and t["again"]:
                lines.append("%s DONE; %s" % (t["id"], board_again.text(t)))
    locks = core.live_locks(con)
    if locks:
        lines.append("LOCKS: " + ", ".join("%s->%s" % (l["name"], l["holder"]) for l in locks))
    tags = board_review.agent_tags(con, tasks, seen)
    if len(tags) > 1:
        lines.append("AGENTS: " + ", ".join("%s (%s)" % (n, s) for n, s, _ in tags))
    return "\n".join(lines)


def render_status_full(con):
    """The full status, with each agent tagged active, idle or away."""
    out = core.render_status(con, plain=True)
    tags = board_review.agent_tags(con)
    line = "AGENTS: " + (", ".join("%s (%s, seen %s)" % (n, s, core.ago(ts) if ts else "never") for n, s, ts in tags)
                         or "none yet")
    return re.sub(r"(?m)^AGENTS: .*$", lambda m: line, out)
