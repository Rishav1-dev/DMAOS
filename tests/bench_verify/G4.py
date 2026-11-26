# G4 (board_struct.py): binary packing like struct, checked against struct. Run from bench/board_src.
import math, os, random, struct, sys
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_struct.py", ["struct", "ctypes", "array", "numpy", "pickle", "marshal"])
import board_struct as m  # noqa: E402
R = random.Random(4)
CODES = {"b": lambda: R.randint(-128, 127), "B": lambda: R.randint(0, 255), "h": lambda: R.randint(-2 ** 15, 2 ** 15 - 1),
         "H": lambda: R.randint(0, 2 ** 16 - 1), "i": lambda: R.randint(-2 ** 31, 2 ** 31 - 1), "I": lambda: R.randint(0, 2 ** 32 - 1),
         "q": lambda: R.randint(-2 ** 63, 2 ** 63 - 1), "Q": lambda: R.randint(0, 2 ** 64 - 1), "?": lambda: R.choice([True, False]),
         "f": lambda: R.choice([0.0, -1.5, 3.25, float("inf")]), "d": lambda: R.uniform(-1e9, 1e9), "c": lambda: bytes([R.randrange(256)])}
for i in range(1500):
    order = R.choice(["", "@", "=", "<", ">", "!"])
    fmt, vals = order, []
    for _ in range(R.randint(0, 5)):
        k = R.random()
        if k < 0.15:
            n = R.randint(0, 6); fmt += "%ds" % n; vals.append(bytes(R.randrange(256) for _ in range(R.randint(0, n + 2))))
        elif k < 0.25:
            fmt += "%dx" % R.randint(1, 3)
        else:
            c = R.choice(list(CODES)); cnt = R.choice([1, 1, 1, 2, 3])
            fmt += (str(cnt) if cnt > 1 else "") + c; vals += [CODES[c]() for _ in range(cnt)]
    assert m.calcsize(fmt) == struct.calcsize(fmt), "calcsize(%r) = %r, want %r" % (fmt, m.calcsize(fmt), struct.calcsize(fmt))
    want = struct.pack(fmt, *vals)
    got = m.pack(fmt, *vals)
    assert got == want, "pack(%r, %r)\n got  %r\n want %r" % (fmt, vals, got, want)
    back, ref = m.unpack(fmt, want), struct.unpack(fmt, want)
    assert len(back) == len(ref) and all(x == y or (isinstance(x, float) and math.isnan(x) and math.isnan(y)) for x, y in zip(back, ref)), "unpack(%r)" % fmt
for fmt, vals in (("b", (128,)), ("B", (-1,)), ("H", (70000,)), ("h", ("x",)), ("i", ()), ("ii", (1,)), ("z", (1,)), ("<@i", (1,))):
    try:
        m.pack(fmt, *vals)
    except ValueError:
        continue
    raise SystemExit("G4 FAIL: pack(%r, %r) must raise ValueError" % (fmt, vals))
try:
    m.unpack("<i", b"abc")
except ValueError:
    pass
else:
    raise SystemExit("G4 FAIL: unpack with the wrong length must raise ValueError")
print("G4 ok")
