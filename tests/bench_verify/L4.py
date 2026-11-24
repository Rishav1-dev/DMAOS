# Check for large task L4 (board_patch.py): make and apply unified diffs. Run from bench/board_src.
import difflib, os, random, re, sys
sys.path.insert(0, ".")
src = open("board_patch.py").read()
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(difflib|subprocess|__import__|importlib)\b", src):
    raise SystemExit("L4 FAIL: board_patch.py may not use difflib, subprocess or importlib")
import board_patch as m  # noqa: E402
R = random.Random(3)
V = ["a", "b", "c", "d", "e", "f", "  x = 1", "", "}", "return y"]


def changes(p):
    return sum(1 for l in p.split("\n") if l[:1] in "+-" and not l.startswith(("+++", "---")))


for i in range(400):
    a = [R.choice(V) for _ in range(R.randint(0, 30))]
    b = list(a)
    for _ in range(R.randint(0, 6)):
        k = R.randint(0, 2)
        if k == 0 and b: del b[R.randrange(len(b))]
        elif k == 1: b.insert(R.randint(0, len(b)), R.choice(V))
        elif b: b[R.randrange(len(b))] = R.choice(V)
    p = m.make_patch(a, b)
    assert m.apply_patch(a, p) == b, "apply(make) failed for\n a=%r\n b=%r\n patch=%r" % (a, b, p)
    ref = "\n".join(difflib.unified_diff(a, b, "a", "b", lineterm=""))
    assert m.apply_patch(a, ref) == b, "a difflib patch did not apply:\n a=%r\n patch=%r" % (a, ref)
    assert changes(p) <= changes(ref), "not minimal: %d changed lines, difflib needs %d\n a=%r\n b=%r" % (changes(p), changes(ref), a, b)
    if a == b:
        assert p == "", "no change must give an empty patch"
    if p and any(l.startswith("-") and not l.startswith("---") for l in p.split("\n")):
        wrong = [l + " #changed" for l in a]  # every context and removed line now differs
        try:
            m.apply_patch(wrong, p)
        except ValueError:
            pass
        else:
            raise SystemExit("L4 FAIL: a patch applied to the wrong base must raise ValueError\n base=%r\n patch=%r" % (wrong, p))
print("L4 ok")
