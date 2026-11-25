# Check for large task X4 (board_frac.py): must behave like Python's fractions.Fraction. Run from bench/board_src.
import operator, os, random, re, sys
from fractions import Fraction
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(fractions|decimal|importlib|__import__)\b", open("board_frac.py").read()):
    raise SystemExit("X4 FAIL: board_frac.py may not use fractions, decimal or importlib")
from board_frac import Frac  # noqa: E402
R = random.Random(6)


def same(f, F):
    return (f.numerator, f.denominator) == (F.numerator, F.denominator)


for s in ("3/4", "-6/8", "2", " 10 ", "0.75", "-1.5", "3/-4", "0", "1e2", "2.5e-1"):
    try:
        want = Fraction(s)
    except (ValueError, ZeroDivisionError):
        want = None
    try:
        got = Frac(s)
    except (ValueError, ZeroDivisionError):
        got = None
    assert (got is None) == (want is None) and (want is None or same(got, want)), "Frac(%r)" % s
OPS = [operator.add, operator.sub, operator.mul, operator.truediv]
for i in range(1500):
    a, b = R.randint(-50, 50), R.choice([R.randint(1, 30), -R.randint(1, 30)])
    c, d = R.randint(-50, 50), R.randint(1, 30)
    x, X = Frac(a, b), Fraction(a, b)
    y, Y = Frac(c, d), Fraction(c, d)
    assert same(x, X), "Frac(%d, %d)" % (a, b)
    op = R.choice(OPS)
    other, Other = (y, Y) if R.random() < 0.7 else (c, c)
    try:
        want = op(X, Other)
    except ZeroDivisionError:
        want = "zero"
    try:
        got = op(x, other)
    except ZeroDivisionError:
        got = "zero"
    assert (want == "zero") == (got == "zero") and (want == "zero" or same(got, want)), "%s(%r, %r)" % (op.__name__, X, Other)
    if R.random() < 0.3 and c:
        assert same(op(c, x), op(c, X)) if op is not operator.truediv or a else True
    assert (x < y) == (X < Y) and (x == y) == (X == Y) and (x <= y) == (X <= Y), "compare %r %r" % (X, Y)
    assert str(x) == str(X), "str(Frac(%d, %d)) = %r, want %r" % (a, b, str(x), str(X))
    assert x == X.numerator if X.denominator == 1 else True
try:
    Frac(1, 0)
except ZeroDivisionError:
    pass
else:
    raise SystemExit("X4 FAIL: Frac(1, 0) must raise ZeroDivisionError")
print("X4 ok")
