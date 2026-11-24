# Check for large task L5 (board_shlex.py): must match Python's shlex (posix mode). Run from bench/board_src.
import os, random, re, shlex, sys
sys.path.insert(0, ".")
src = open("board_shlex.py").read()
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(shlex|subprocess|__import__|importlib)\b", src.replace("board_shlex", "")):
    raise SystemExit("L5 FAIL: board_shlex.py may not use shlex, subprocess or importlib")
import board_shlex as m  # noqa: E402
R = random.Random(9)
PIECES = ["a", "bc", "x=1", " ", "  ", "\t", "\n", "'", '"', "\\", "\\ ", "\\'", '\\"', "$HOME", "*", ";", "|", "é", "'it''s'", '"a b"', "''", '""', "--flag"]
for i in range(800):
    s = "".join(R.choice(PIECES) for _ in range(R.randint(0, 10)))
    try:
        want = ("ok", shlex.split(s))
    except ValueError:
        want = ("error", None)
    try:
        got = ("ok", m.split(s))
    except ValueError:
        got = ("error", None)
    assert got == want, "split(%r) = %r, want %r" % (s, got, want)
for i in range(300):
    w = "".join(R.choice(PIECES + ["", "@", "%", "+", ",", ":", "/", "."]) for _ in range(R.randint(0, 5)))
    assert m.quote(w) == shlex.quote(w), "quote(%r) = %r, want %r" % (w, m.quote(w), shlex.quote(w))
    ws = [w, "plain", "two words"]
    assert m.join(ws) == shlex.join(ws), "join(%r)" % ws
    assert m.split(m.join(ws)) == ws, "split(join(x)) must give x back"
print("L5 ok")
