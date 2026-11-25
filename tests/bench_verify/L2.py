# Check for large task L2 (board_expr.py): must evaluate like Python. Run from bench/board_src.
import os, random, re, sys
sys.path.insert(0, ".")
src = open("board_expr.py").read()
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(eval|exec|ast|__import__|importlib)\b|(?<!re\.)\bcompile\b", src):
    raise SystemExit("L2 FAIL: board_expr.py may not use eval, exec, compile, ast or importlib")
import board_expr as m  # noqa: E402
R = random.Random(11)
ENV = {"x": 3, "y": -2.5, "rate": 0.25, "n": 7}
FN = {"abs": abs, "min": min, "max": max, "round": round}


def gen(d=0):
    if d > 3 or R.random() < 0.3:
        return R.choice(["0", "1", "2", "3", "7", "10", "2.5", "0.5", "x", "y", "rate", "n"])
    k = R.randint(0, 9)
    if k == 0: return "-" + gen(d + 1)
    if k == 1: return "(" + gen(d + 1) + ")"
    if k == 2: return "%s ** %d" % (R.choice(["2", "3", "x", "(" + gen(d + 1) + ")"]), R.randint(0, 3))
    if k == 3: return "%s(%s)" % (R.choice(["abs", "round"]), gen(d + 1))
    if k == 4: return "%s(%s, %s)" % (R.choice(["min", "max"]), gen(d + 1), gen(d + 1))
    return "%s %s %s" % (gen(d + 1), R.choice(["+", "-", "*", "/", "//", "%"]), gen(d + 1))


def py(e):
    try:
        return ("ok", eval(e, {"__builtins__": {}}, dict(ENV, **FN)))
    except ZeroDivisionError:
        return ("zero", None)


fixed = ["-2 ** 2", "2 ** 3 ** 2", "2 ** -1", "-(3)", "+4 - -2", "7 // 2 * 3", "7 % -3", "-7 // 2", "10 / 4", "round(2.675, 2)",
         "max(1, 2.5) * min(3, n)", "abs(-x) + 1", "((1))", "2*3+4*5", "1 - 2 - 3", "2 ** 0.5 ** 2"]
for e in fixed + [gen() for _ in range(500)]:
    kind, want = py(e)
    try:
        got = ("ok", m.evaluate(e, ENV))
    except ZeroDivisionError:
        got = ("zero", None)
    assert got == (kind, want) and type(got[1]) is type(want), "evaluate(%r) = %r, want %r" % (e, got, (kind, want))
for bad in ("", "1 +", "(1", "1)", "2 3", "foo", "1 ** ", "max(1,)", "abs(1, 2)", "1 + * 2", "x y", "3 $ 4"):
    try:
        m.evaluate(bad, ENV)
    except ValueError:
        continue
    raise SystemExit("L2 FAIL: evaluate(%r) must raise ValueError" % bad)
print("L2 ok")
