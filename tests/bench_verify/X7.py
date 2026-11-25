# Check for large task X7 (board_glob.py): must match Python's fnmatch.fnmatchcase. Run from bench/board_src.
import fnmatch, os, random, re, sys
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(fnmatch|glob|importlib|__import__)\b", open("board_glob.py").read().replace("board_glob", "")):
    raise SystemExit("X7 FAIL: board_glob.py may not use fnmatch, glob or importlib")
import board_glob as m  # noqa: E402
R = random.Random(17)
PP = ["*", "?", "a", "b", ".", "[ab]", "[!a]", "[a-c]", "[]a]", "[!]]", "[", "]", "\\", "x*y", "[^b]", "-", "[a-]", "**"]
NN = ["a", "b", "c", ".", "]", "[", "-", "x", "y", "\\", "^", "!", "ab"]
for i in range(1500):
    pat = "".join(R.choice(PP) for _ in range(R.randint(0, 4)))
    name = "".join(R.choice(NN) for _ in range(R.randint(0, 5)))
    want = fnmatch.fnmatchcase(name, pat)
    got = m.match(name, pat)
    assert got is want, "match(%r, %r) = %r, want %r" % (name, pat, got, want)
names = ["a.py", "b.txt", "A.PY", "x.py", "lib/c.py"]
assert m.filter(names, "*.py") == [n for n in names if fnmatch.fnmatchcase(n, "*.py")]
print("X7 ok")
