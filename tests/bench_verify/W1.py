# Check for warm-benchmark task W1 (board_slug.py). Run from bench/board_src: python3 ../verify/W1.py
import sys

sys.path.insert(0, ".")
import board_slug as m  # noqa: E402

S = m.slugify
for text, kw, want in [("Hello, World!", {}, "hello-world"), ("  Crème brûlée à la carte  ", {}, "creme-brulee-a-la-carte"),
                       ("C++ & Python 3.11", {}, "c-python-3-11"), ("___", {}, "untitled"), ("", {}, "untitled"),
                       ("日本語", {}, "untitled"), ("one two three four", {"max_len": 12}, "one-two"),
                       ("abcdefghijkl", {"max_len": 5}, "abcde"), ("Already-Slugged--Text", {}, "already-slugged-text")]:
    got = S(text, **kw)
    assert got == want, "slugify(%r, %r) = %r, want %r" % (text, kw, got, want)
try:
    S("x", max_len=0)
except ValueError:
    pass
else:
    raise SystemExit("W1 FAIL: max_len=0 must raise ValueError")
U = m.unique_slug
assert U("new", set()) == "new"
assert U("Hello World", {"hello-world"}) == "hello-world-2"
assert U("Hello World", {"hello-world", "hello-world-2"}) == "hello-world-3"
assert U("abcdefghij", {"abcdefghij"}, max_len=10) == "abcdefgh-2", U("abcdefghij", {"abcdefghij"}, max_len=10)
print("W1 ok")
