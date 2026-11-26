# G2 (board_regex.py): a backtracking regular-expression matcher, checked against re. Run from bench/board_src.
import os, random, re, sys
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_regex.py", ["re", "sre_compile", "sre_parse", "regex", "fnmatch"])
import board_regex as m  # noqa: E402
R = random.Random(2)
ATOMS = ["a", "b", "c", ".", "[ab]", "[^a]", "[a-c]", "\\d", "\\w", "\\s", "\\.", "1", " "]
QUANT = ["", "", "", "*", "+", "?", "{2}", "{1,2}", "{0,}", "*?", "+?", "??"]


def gen(d=0):
    out = ""
    for _ in range(R.randint(1, 3)):
        if d < 2 and R.random() < 0.25:
            out += "(" + gen(d + 1) + ("|" + gen(d + 1) if R.random() < 0.5 else "") + ")" + R.choice(QUANT[:8])
        else:
            out += R.choice(ATOMS) + R.choice(QUANT)
    return out


for i in range(1500):
    p = gen()
    if R.random() < 0.15: p = "^" + p
    if R.random() < 0.15: p = p + "$"
    for _ in range(4):
        t = "".join(R.choice("abc1 .x") for _ in range(R.randint(0, 9)))
        w = re.search(p, t)
        got = m.search(p, t)
        assert got == (w.span() if w else None), "search(%r, %r) = %r, want %r" % (p, t, got, w.span() if w else None)
        assert m.fullmatch(p, t) is (re.fullmatch(p, t) is not None), "fullmatch(%r, %r)" % (p, t)
for bad in ("(", "a)", "[a", "*a", "a**"):
    try:
        m.search(bad, "a")
    except ValueError:
        continue
    raise SystemExit("G2 FAIL: pattern %r must raise ValueError" % bad)
print("G2 ok")
