# Check for benchmark task T2 (parse_range in board_web.py). Run from bench/board_src: python3 ../verify/T2.py
import sys

sys.path.insert(0, ".")
import board_web as m  # noqa: E402

R = m.parse_range
assert issubclass(m.RangeNotSatisfiable, ValueError), "RangeNotSatisfiable must be a ValueError"
assert R(None, 1000) is None and R("", 1000) is None, "no header: serve the whole file"
cases = [
    ("bytes=0-99", 1000, [(0, 99)]),
    ("bytes=900-", 1000, [(900, 999)]),
    ("bytes=-100", 1000, [(900, 999)]),
    ("bytes=-5000", 1000, [(0, 999)]),
    ("bytes=0-1999", 1000, [(0, 999)]),
    ("bytes= 0-9 , 20-29", 100, [(0, 9), (20, 29)]),
    ("bytes=0-9,5-20,21-30", 100, [(0, 30)]),
    ("bytes=50-60,0-5", 100, [(0, 5), (50, 60)]),
    ("bytes=0-1,2000-3000", 1000, [(0, 1)]),
    ("Bytes=0-0", 10, [(0, 0)]),
]
for header, size, want in cases:
    got = R(header, size)
    assert got == want, "parse_range(%r, %d) = %r, want %r" % (header, size, got, want)
for header, size in (("bytes=1000-1100", 1000), ("bytes=0-0", 0), ("bytes=-0", 100)):
    try:
        R(header, size)
    except m.RangeNotSatisfiable:
        continue
    raise SystemExit("T2 FAIL: %r on size %d must raise RangeNotSatisfiable" % (header, size))
for header in ("items=0-1", "bytes=", "bytes=a-b", "bytes=5-3", "bytes=-", "bytes=0-1,,2-3", "bytes=1-2-3",
               "bytes=" + ",".join(["0-1"] * 11)):
    try:
        R(header, 1000)
    except m.RangeNotSatisfiable:
        raise SystemExit("T2 FAIL: %r is malformed, not unsatisfiable" % header)
    except ValueError:
        continue
    raise SystemExit("T2 FAIL: no ValueError for %r" % header)
print("T2 ok")
