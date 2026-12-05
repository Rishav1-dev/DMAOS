# Check for task P6 (p6_match.py, p6_format.py): must match difflib. Run from bench/board_src.
import difflib, os, random, re, sys
sys.path.insert(0, ".")
STRICT = os.environ.get("BENCH_ALLOW_STDLIB") != "1"
for path in ("p6_match.py", "p6_format.py"):
    if STRICT and re.search(r"\b(difflib|importlib|__import__)\b", open(path, encoding="utf-8").read()):
        raise SystemExit("P6 FAIL: %s may not use difflib or importlib" % path)
import p6_match as M  # noqa: E402
import p6_format as F  # noqa: E402

R = random.Random(606)


def same(name, got, want, *args):
    if got != want:
        raise SystemExit("P6 FAIL: %s%s\n  got  %r\n  want %r" % (name, "".join("\n  " + repr(a)[:300] for a in args), got, want))


def seq():
    k = R.random()
    if k < .35:
        return "".join(R.choice("abcde  \n") for _ in range(R.randint(0, 40)))
    if k < .7:
        return [R.choice(["x\n", "y\n", "z\n", "\n", "def f():\n", "    pass\n", "return\n"]) for _ in range(R.randint(0, 30))]
    n = R.randint(150, 320)  # long enough for the popular-element heuristic
    return [R.choice(["common\n"] * 8 + ["l%d\n" % R.randint(0, 60)]) for _ in range(n)]


def mutate(a):
    b = list(a)
    for _ in range(R.randint(0, 8)):
        op = R.random()
        k = R.randint(0, len(b))
        if op < .4 and b:
            del b[min(k, len(b) - 1)]
        elif op < .8:
            b.insert(k, R.choice(list(a) or ["new\n"]) if R.random() < .5 else ("n%d\n" % R.randint(0, 9) if not isinstance(a, str) else "q"))
        elif b:
            b[min(k, len(b) - 1)] = "changed\n" if not isinstance(a, str) else "Z"
    return "".join(b) if isinstance(a, str) else b


def junk_space(x):
    return x in " \n"


for i in range(1500):
    a = seq()
    b = mutate(a) if R.random() < .8 else seq()
    if type(a) is not type(b):
        b = a
    isj = junk_space if R.random() < .25 else None
    aj = R.random() < .8
    s, t = M.SequenceMatcher(isj, a, b, aj), difflib.SequenceMatcher(isj, a, b, aj)
    args = (a, b, isj is not None, aj)
    same("get_matching_blocks", [tuple(x) for x in s.get_matching_blocks()], [tuple(x) for x in t.get_matching_blocks()], *args)
    same("get_opcodes", [tuple(x) for x in s.get_opcodes()], [tuple(x) for x in t.get_opcodes()], *args)
    same("ratio", s.ratio(), t.ratio(), *args)
    same("quick_ratio", s.quick_ratio(), t.quick_ratio(), *args)
    same("real_quick_ratio", s.real_quick_ratio(), t.real_quick_ratio(), *args)
    alo, ahi = sorted((R.randint(0, len(a)), R.randint(0, len(a))))
    blo, bhi = sorted((R.randint(0, len(b)), R.randint(0, len(b))))
    same("find_longest_match", tuple(s.find_longest_match(alo, ahi, blo, bhi)), tuple(t.find_longest_match(alo, ahi, blo, bhi)),
         *(args + (alo, ahi, blo, bhi)))
    c = mutate(b)
    s.set_seq1(c), t.set_seq1(c)
    same("get_opcodes after set_seq1", [tuple(x) for x in s.get_opcodes()], [tuple(x) for x in t.get_opcodes()], c, b)
    s.set_seqs(b, a), t.set_seqs(b, a)
    same("ratio after set_seqs", s.ratio(), t.ratio(), b, a)

for i in range(2000):
    a = [x if x.endswith("\n") else x + "\n" for x in (seq() if R.random() < .7 else [])]
    if isinstance(a, str):
        a = a.splitlines(True)
    b = mutate(a) if R.random() < .85 else []
    ops = difflib.SequenceMatcher(None, a, b).get_opcodes()
    k = dict(fromfile=R.choice(["", "a.py"]), tofile=R.choice(["", "b.py"]), fromfiledate=R.choice(["", "2026-12-04"]),
             tofiledate=R.choice(["", "2026-12-05"]), n=R.choice([0, 1, 3, 5]), lineterm=R.choice(["\n", ""]))
    same("unified_diff", F.unified_diff(a, b, opcodes=ops, **k), list(difflib.unified_diff(a, b, **k)), a, b, k)
    same("context_diff", F.context_diff(a, b, opcodes=ops, **k), list(difflib.context_diff(a, b, **k)), a, b, k)
print("P6 ok")
