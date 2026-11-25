# Check for large task X1 (board_csvpy.py): must match Python's csv module (excel dialect). Run from bench/board_src.
import csv, io, os, random, re, sys
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(csv|importlib|__import__)\b", open("board_csvpy.py").read().replace("board_csvpy", "")):
    raise SystemExit("X1 FAIL: board_csvpy.py may not use csv or importlib")
import board_csvpy as m  # noqa: E402
R = random.Random(21)
P = ["a", "b c", ",", '"', '""', "\n", "\r\n", " ", "", "x,y", 'q"q', "é", "1.5", "\t"]
for i in range(500):
    rows = [["".join(R.choice(P) for _ in range(R.randint(0, 3))) for _ in range(R.randint(1, 4))] for _ in range(R.randint(1, 4))]
    buf = io.StringIO(); csv.writer(buf).writerows(rows); want = buf.getvalue()
    got = m.writer(rows)
    assert got == want, "writer(%r)\n got  %r\n want %r" % (rows, got, want)
    assert m.reader(want) == [r for r in csv.reader(io.StringIO(want, newline=""))], "reader(%r)" % want
for text in ['a,"b""c",d\r\n', "x,y\n1,2", '"a\nb",c', "a,b,", 'a,b"c,d', ' "x",y', "", "\n\n", "a;b"]:
    want = [r for r in csv.reader(io.StringIO(text, newline=""))]
    assert m.reader(text) == want, "reader(%r) = %r, want %r" % (text, m.reader(text), want)
assert [r for r in csv.reader(io.StringIO("a;b;c", newline=""), delimiter=";")] == m.reader("a;b;c", delimiter=";")
print("X1 ok")
