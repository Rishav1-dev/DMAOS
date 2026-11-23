#!/usr/bin/env python3
"""Records the text every board command prints in one fixed scenario, so a change in output can be listed exactly.

    python3 tests/output_snapshot.py record FILE.json       run the scenario and save every output
    python3 tests/output_snapshot.py compare BEFORE AFTER   list the commands whose output changed, with sizes
Times and "ago" texts are normalised so only real changes show up.
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
BOARD = os.path.join(HERE, "..", "board.py")
ROOT = "/tmp/board-snapshot"

STEPS = [
    ("add T1", ["add", "Module A", "--files", "lib/a.py", "--as", "owner"]),
    ("add T2 (needs T1)", ["add", "Module B", "--files", "lib/b.py", "--needs", "T1", "--as", "owner"]),
    ("add T3", ["add", "Module C", "--files", "lib/c.py", "--as", "owner"]),
    ("status A1 (first call)", ["status", "--as", "A1"]),
    ("status A2 (first call)", ["status", "--as", "A2"]),
    ("next A1", ["next", "--as", "A1"]),
    ("claim T2 (refused: needs T1)", ["claim", "T2", "--as", "A1"]),
    ("claim T1", ["claim", "T1", "--as", "A1"]),
    ("claim T1 (taken)", ["claim", "T1", "--as", "A2"]),
    ("show T1", ["show", "T1"]),
    ("heartbeat", ["heartbeat", "--as", "A1"]),
    ("lock git", ["lock", "git", "--as", "A1"]),
    ("locks", ["locks"]),
    ("unlock git", ["unlock", "git", "--as", "A1"]),
    ("post", ["post", "heads up", "--as", "A1"]),
    ("inbox", ["inbox", "--as", "A2"]),
    ("@write", "lib/a.py"),
    ("submit T1", ["submit", "T1", "--as", "A1", "--how", "run lib/a.py", "--result", "built A"]),
    ("status A2 (after submit)", ["status", "--as", "A2"]),
    ("test T1", ["test", "T1", "--as", "A2"]),
    ("fail T1", ["fail", "T1", "--as", "A2", "--reason", "crashes on empty input"]),
    ("status A1 (after fail)", ["status", "--as", "A1"]),
    ("claim T1 (again)", ["claim", "T1", "--as", "A1"]),
    ("@write", "lib/a.py"),
    ("submit T1 (again)", ["submit", "T1", "--as", "A1", "--how", "run lib/a.py", "--result", "fixed A"]),
    ("test T1 (again)", ["test", "T1", "--as", "A2"]),
    ("pass T1", ["pass", "T1", "--as", "A2"]),
    ("lock git (tester)", ["lock", "git", "--as", "A2"]),
    ("done T1", ["done", "T1", "--as", "A2", "--result", "pushed abc123"]),
    ("status A1 (end)", ["status", "--as", "A1"]),
    ("status (owner view)", ["status"]),
    ("handoff T2", ["handoff", "T2", "--as", "A1"]),
    ("diff T1", ["diff", "T1"]),
    ("claim T3", ["claim", "T3", "--as", "A1"]),
    ("release T3", ["release", "T3", "--as", "A1"]),
    ("needs T3", ["needs", "T3", "T1", "--as", "owner"]),
    ("remove T3", ["remove", "T3", "--as", "owner"]),
    ("audit", ["audit"]),
    ("sweep", ["sweep"]),
    ("prompt", ["prompt", "--as", "A1"]),
    ("usage", ["usage"]),
]


def normalise(text):
    text = re.sub(r"\b\d{2}:\d{2}\b", "HH:MM", text)
    text = re.sub(r"\b(just now|\d+[smhd] ago)\b", "<ago>", text)
    text = re.sub(r"board time [\d.]+s", "board time <t>s", text)
    text = re.sub(r"\(\d+ min\)", "(<n> min)", text)
    text = re.sub(r"frees in \d+ min", "frees in <n> min", text)
    return text


def record(outfile):
    shutil.rmtree(ROOT, ignore_errors=True)
    os.makedirs(ROOT + "/proj/lib")
    os.makedirs(ROOT + "/out")
    for n in "abc":
        with open("%s/proj/lib/%s.py" % (ROOT, n), "w") as f:
            f.write("# %s\n" % n)
    env = dict(os.environ, BOARD_DB=ROOT + "/b.db", BOARD_OUT=ROOT + "/out", BOARD_ROOT=ROOT + "/proj",
               BOARD_CONTAINER_LOG=ROOT + "/log", BOARD_USAGE="1")
    res, writes = {}, 0
    for label, args in STEPS:
        if label == "@write":
            writes += 1
            with open("%s/proj/%s" % (ROOT, args), "a") as f:
                f.write("def work%d():\n    return %d\n" % (writes, writes))
            continue
        r = subprocess.run([sys.executable, BOARD] + args, env=env, capture_output=True, text=True)
        res[label] = {"cmd": args[0], "out": normalise(r.stdout + r.stderr), "code": r.returncode}
    with open(outfile, "w") as f:
        json.dump(res, f, indent=1)
    print("recorded %d command outputs, %d characters in %s" % (len(res), sum(len(v["out"]) for v in res.values()), outfile))


def compare(before, after):
    a, b = json.load(open(before)), json.load(open(after))
    changed, same, new, gone = [], 0, [], [k for k in a if k not in b]
    for k, v in b.items():
        if k not in a:
            new.append(k)
        elif a[k]["out"] != v["out"]:
            changed.append((k, v["cmd"], len(a[k]["out"]), len(v["out"])))
        else:
            same += 1
    print("%-34s %8s %8s %7s" % ("step (command)", "before", "after", "change"))
    for k, cmd, x, y in changed:
        print("%-34s %8d %8d %+6d%%" % (k, x, y, round((y - x) * 100.0 / max(x, 1))))
    print("\nchanged: %d  unchanged: %d  new: %d  missing: %d" % (len(changed), same, len(new), len(gone)))
    cmds = sorted({c for _, c, _, _ in changed})
    print("commands with changed output: " + ", ".join(cmds))
    tb, ta = sum(len(v["out"]) for v in a.values()), sum(len(v["out"]) for v in b.values())
    print("total characters in the scenario: %d -> %d (%+d%%)" % (tb, ta, round((ta - tb) * 100.0 / max(tb, 1))))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "record":
        record(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "compare":
        compare(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
