# Check for warm-benchmark task W2 (board_wrap.py). Run from bench/board_src: python3 ../verify/W2.py
import sys

sys.path.insert(0, ".")
import board_wrap as m  # noqa: E402

W = m.wrap
for text, width, want in [("the quick brown fox jumps", 10, "the quick\nbrown fox\njumps"), ("a\nb   c", 80, "a b c"),
                          ("one two\n\n\nthree", 5, "one\ntwo\n\nthree"), ("abcdefghij", 4, "abcd\nefgh\nij"),
                          ("xx abcdefghij yy", 4, "xx\nabcd\nefgh\nij\nyy"), ("abcdefg h", 3, "abc\ndef\ng h"),
                          ("", 10, ""), ("  \n ", 10, ""), ("exactly ten", 11, "exactly ten"),
                          ("  lead and trail  \n\n  second para ", 20, "lead and trail\n\nsecond para")]:
    got = W(text, width)
    assert got == want, "wrap(%r, %d) = %r, want %r" % (text, width, got, want)
try:
    W("x", 0)
except ValueError:
    pass
else:
    raise SystemExit("W2 FAIL: width 0 must raise ValueError")
print("W2 ok")
