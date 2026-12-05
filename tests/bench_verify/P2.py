# Check for task P2 (p2_spec.py, p2_fields.py): must match format() and string.Formatter. Run from bench/board_src.
import ast, math, os, random, re, string, sys
sys.path.insert(0, ".")
STRICT = os.environ.get("BENCH_ALLOW_STDLIB") != "1"


def fail(msg):
    raise SystemExit("P2 FAIL: " + msg)


if STRICT:
    src = open("p2_spec.py", encoding="utf-8").read()
    if re.search(r"\b(decimal|importlib|__import__|eval|exec)\b", src):
        fail("p2_spec.py may not use decimal, importlib, eval or exec")
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.JoinedStr):
            fail("p2_spec.py may not use f-strings (line %d)" % n.lineno)
        if isinstance(n, ast.Name) and n.id in ("format", "__format__", "format_map"):
            fail("p2_spec.py may not use %s (line %d)" % (n.id, n.lineno))
        if isinstance(n, ast.Attribute) and n.attr in ("format", "__format__", "format_map"):
            fail("p2_spec.py may not use .%s (line %d)" % (n.attr, n.lineno))
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod) and isinstance(n.left, ast.Constant) \
                and isinstance(n.left.value, (str, bytes)):
            fail("p2_spec.py may not use %% on strings (line %d)" % n.lineno)
    src = open("p2_fields.py", encoding="utf-8").read()
    if re.search(r"\b(Formatter|format_map|_string|importlib|__import__|eval|exec)\b|\.format\s*\(", src):
        fail("p2_fields.py may not use Formatter, format_map, _string, .format(, importlib, eval or exec")
import p2_spec as S  # noqa: E402
import p2_fields as F  # noqa: E402

R = random.Random(202)


def call(f, *a):
    try:
        return f(*a)
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, OverflowError) as e:
        return type(e).__name__


def spec(kind):
    s = ""
    if R.random() < .3:
        s += R.choice(["", "*", "0", " ", "x"]) + R.choice("<>^=")
    if R.random() < .3:
        s += R.choice("+- ")
    if R.random() < .2:
        s += "#"
    if R.random() < .2:
        s += "0"
    if R.random() < .5:
        s += str(R.randint(0, 25))
    if R.random() < .25:
        s += R.choice(",_")
    if R.random() < .5:
        s += "." + str(R.randint(0, 20))
    types = {"int": "bcdoxX" + "eEfFgG%" + "s", "float": "eEfFgG%" + "d", "str": "s" + "d"}[kind]
    if R.random() < .8:
        s += R.choice(types)
    return s


def val(kind):
    if kind == "int":
        return R.choice([0, 1, -1, 7, 255, -256, 65, 0x10FFFF, 10 ** R.randint(0, 30) * R.choice([1, -1]) + R.randint(-9, 9)])
    if kind == "str":
        return R.choice(["", "a", "hello", "wörld", "x" * 30])
    return R.choice([0.0, -0.0, 0.5, 1.5, 2.5, 0.125, 2.675, 1e16, 1.5e-7, 123456.789, -3.14159, 1e300, 5e-324,
                     math.inf, -math.inf, math.nan, R.uniform(-1e6, 1e6), R.random(), 10 ** R.randint(-20, 20) * R.random()])


for i in range(8000):
    kind = R.choice(["int", "float", "str", "float"])
    v, sp = val(kind), spec(kind)
    got, want = call(S.format_value, v, sp), call(format, v, sp)
    if got != want:
        fail("format_value(%r, %r)\n  got  %r\n  want %r" % (v, sp, got, want))

ARGS = (3.5, "abc", [1, 2, 3], {"key": "v", "0": "zero"}, 42, complex(1, 2))
KW = {"name": "Ann", "w": 8, "p": 2, "d": {"key": [1, 2]}, "obj": complex(1, 2), "s": "x'y"}
PIECES = ["text ", "{{", "}}", "{}", "{0}", "{1}", "{4}", "{name}", "{0.real}", "{5.imag}", "{2[1]}", "{3[key]}", "{3[0]}",
          "{d[key][0]}", "{obj.real:>8}", "{!r}", "{1!s:>10}", "{s!a}", "{s!r:^12}", "{:{w}}", "{0:{w}.{p}f}", "{4:x}",
          "{name:*^{w}}", "{4:{}}", "{9}", "{nope}", "{0.nope}", "{2[9]}", "{", "}", "{0!x}", "{0:{1:{2}}}", "{0[}",
          "{0!}", "{:}", "{name!r:}", "{ }", "{0[1][}", "{3[key]!r}", "é", "\n"]
for i in range(6000):
    t = "".join(R.choice(PIECES) for _ in range(R.randint(1, 5)))
    got, want = call(F.vformat, t, ARGS, KW), call(string.Formatter().vformat, t, ARGS, KW)
    if got != want:
        fail("vformat(%r)\n  got  %r\n  want %r" % (t, got, want))
print("P2 ok")
