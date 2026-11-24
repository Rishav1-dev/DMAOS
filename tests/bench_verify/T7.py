# Check for benchmark task T7 (board_semver.py). Run from bench/board_src: python3 ../verify/T7.py
import sys

sys.path.insert(0, ".")
import board_semver as m  # noqa: E402

V = m.parse_version
assert V("1.2.3") == (1, 2, 3, ()), V("1.2.3")
assert V("v1.2.3-alpha.1") == (1, 2, 3, ("alpha", 1)), "leading v, numeric identifiers become ints"
assert V("1.0.0+build.5") == (1, 0, 0, ()), "build metadata is ignored"
assert V("10.20.30-rc.1+x") == (10, 20, 30, ("rc", 1))
for bad in ("1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.-3", "", "a.b.c", "1.2.3-", "1.2.3-01", "1.2.3-a..b"):
    try:
        V(bad)
    except ValueError:
        continue
    raise SystemExit("T7 FAIL: no ValueError for version %r" % bad)

C = m.compare
order = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11",
         "1.0.0-rc.1", "1.0.0", "1.0.1", "1.1.0", "2.0.0", "10.0.0"]
for a, b in zip(order, order[1:]):
    assert C(a, b) == -1 and C(b, a) == 1, "%s must come before %s" % (a, b)
assert C("1.0.0+a", "v1.0.0+b") == 0, "build metadata does not count"

S = m.satisfies
yes = [("1.2.3", "^1.2.0"), ("0.2.5", "^0.2.3"), ("0.0.3", "^0.0.3"), ("1.2.9", "~1.2.3"), ("1.5.0", ">=1.2.0 <2.0.0"),
       ("3.1.0", "<1.0.0 || >=3.0.0"), ("0.5.0", "<1.0.0 || >=3.0.0"), ("1.2.7", "1.2.x"), ("1.9.9", "1.x"),
       ("5.0.0", "*"), ("1.2.3", "=1.2.3"), ("1.2.3", "1.2.3"), (" 1.2.3 ", "  >=1.0.0   <=1.2.3 "),
       ("1.0.0-beta", ">=1.0.0-alpha"), ("1.0.0-beta", "<1.0.0"), ("2.0.0", ">1.9.9")]
no = [("2.0.0", "^1.2.0"), ("0.3.0", "^0.2.3"), ("0.0.4", "^0.0.3"), ("1.3.0", "~1.2.3"), ("2.0.0", ">=1.2.0 <2.0.0"),
      ("2.0.0", "<1.0.0 || >=3.0.0"), ("1.3.0", "1.2.x"), ("2.0.0", "1.x"), ("1.2.4", "1.2.3"), ("1.2.3", ">1.2.3"),
      ("1.1.9", "^1.2.0")]
for v, r in yes:
    assert S(v, r) is True, "satisfies(%r, %r) should be True" % (v, r)
for v, r in no:
    assert S(v, r) is False, "satisfies(%r, %r) should be False" % (v, r)
for bad in (">>1.0.0", "^", "1.2.3 ||", "^1.2", "~1", ">=1.x", "", "1.2.3 - 2.0.0"):
    try:
        S("1.2.3", bad)
    except ValueError:
        continue
    raise SystemExit("T7 FAIL: no ValueError for range %r" % bad)
print("T7 ok")
