# G3 (board_toml.py): a TOML parser, checked against tomllib. Run from bench/board_src.
import math, os, random, sys, tomllib
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_toml.py", ["tomllib", "tomli", "toml", "configparser", "json", "ast"])
import board_toml as m  # noqa: E402
R = random.Random(3)
KEYCH = "abcxyz_-019"


def key(suffix=""):
    k = "".join(R.choice(KEYCH) for _ in range(R.randint(1, 6))) + suffix
    return k if R.random() < 0.7 else '"%s.%s"' % (k, k)


def sval():
    s = "".join(R.choice(['a', ' ', '"', '\\', '\t', 'é', '\n', "'", 'z']) for _ in range(R.randint(0, 6)))
    if "'" not in s and "\n" not in s and R.random() < 0.3:
        return "'%s'" % s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t").replace("\n", "\\n") + '"'


def val(d=0):
    k = R.randint(0, 7 if d < 2 else 4)
    if k == 0: return R.choice(["0", "-17", "+42", "1_000", "0x1F", "0o17", "0b101", "9223372036854775807"])
    if k == 1: return R.choice(["3.14", "-0.5", "1e6", "6.02E+23", "1_0.5", "inf", "-inf", "+1.5e-3"])
    if k == 2: return R.choice(["true", "false"])
    if k in (3, 4): return sval()
    if k == 5: return "[" + ", ".join(val(d + 1) for _ in range(R.randint(0, 3))) + R.choice(["", ","]) + "]"
    if k == 6: return "[\n  " + ",\n  ".join(val(d + 1) for _ in range(R.randint(1, 3))) + ",\n]"
    return "{" + ", ".join("%s = %s" % (key(str(j)), val(d + 1)) for j in range(R.randint(0, 3))) + "}"


def doc():
    lines, n = ["# generated"], 0
    for j in range(R.randint(1, 5)):
        lines.append("%s = %s  # c" % (key(str(j)), val()))
    for t in range(R.randint(0, 3)):
        lines.append(R.choice(["[tbl%d]" % t, "[tbl%d.sub]" % t, "[[arr%d]]" % t, "[[arr%d]]" % t]))
        for j in range(R.randint(0, 3)):
            lines.append("%s = %s" % (key(str(j)), val()))
    lines.append('multi = """\nline one\n  line "two"\\\n   joined"""')
    lines.append("lit = '''raw \\n text'''")
    lines.append("dotted.a.b = 1")
    return "\n".join(lines) + "\n"


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if type(a) is not type(b): return False
    if isinstance(a, dict): return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list): return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


n = 0
while n < 400:
    text = doc()
    try:
        want = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        continue  # the generator made a duplicate key: skip, as TOML forbids it
    n += 1
    got = m.loads(text)
    assert same(got, want), "loads(%r)\n got  %r\n want %r" % (text, got, want)
for bad in ("a = 1\na = 2", "[t]\n[t]", 'a = "x', 'a = "\\q"', "a = 01", "a = 1 2", "= 1", "a = [1,,2]", "a = {b = 1,}",
            "[a]\nb = 1\n[a.b]", "a = 1979-05-27T", "a = .5", "a = 1.", "a = tru", "a.b = 1\na = 2", "a = '''x"):
    try:
        m.loads(bad)
    except ValueError:
        continue
    raise SystemExit("G3 FAIL: loads(%r) must raise ValueError" % bad)
print("G3 ok")
