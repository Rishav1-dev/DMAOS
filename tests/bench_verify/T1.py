# Check for benchmark task T1 (board_cron.py). Run from bench/board_src: python3 ../verify/T1.py
import sys
from datetime import datetime as D

sys.path.insert(0, ".")
import board_cron as m  # noqa: E402

P = m.parse_cron
full = lambda lo, hi: list(range(lo, hi + 1))
assert P("*/15 0 1,15 * 1-5") == ([0, 15, 30, 45], [0], [1, 15], full(1, 12), [1, 2, 3, 4, 5]), P("*/15 0 1,15 * 1-5")
assert P("0-30/10 9-17/4 * 6 7") == ([0, 10, 20, 30], [9, 13, 17], full(1, 31), [6], [0]), "ranges with steps, weekday 7 = Sunday"
assert P(" 5  4 * * 0,6 ") == ([5], [4], full(1, 31), full(1, 12), [0, 6]), "extra spaces"
assert P("1,1,3-4,2 * * * *")[0] == [1, 2, 3, 4], "sorted, no duplicates"
for bad in ("* * * *", "* * * * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8",
            "*/0 * * * *", "a * * * *", "5-3 * * * *", "1- * * * *", ",1 * * * *", "", "1/2 * * * *"):
    try:
        P(bad)
    except ValueError:
        continue
    raise SystemExit("T1 FAIL: no ValueError for %r" % bad)

N = m.next_run
assert N("30 9 * * *", D(2026, 11, 24, 9, 30)) == D(2026, 11, 25, 9, 30), "strictly after"
assert N("30 9 * * *", D(2026, 11, 24, 9, 29, 59)) == D(2026, 11, 24, 9, 30), "seconds dropped"
assert N("0 0 1 1 *", D(2026, 6, 1)) == D(2027, 1, 1), "next year"
assert N("0 12 * * 1", D(2026, 11, 24, 13, 0)) == D(2026, 11, 30, 12, 0), "next Monday"
assert N("0 0 13 * 5", D(2026, 11, 24)) == D(2026, 11, 27), "day of month OR weekday when both are set"
assert N("0 0 29 2 *", D(2026, 3, 1)) == D(2028, 2, 29), "leap day"
assert N("*/20 * * * *", D(2026, 12, 31, 23, 59)) == D(2027, 1, 1, 0, 0), "rolls over the year"
try:
    N("0 0 30 2 *", D(2026, 1, 1))
except ValueError:
    pass
else:
    raise SystemExit("T1 FAIL: 30 February must raise ValueError")
print("T1 ok")
