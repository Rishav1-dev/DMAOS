# Check for large task X8 (board_isodate.py): ISO 8601 calendar dates, week dates and ordinal dates. Run from bench/board_src.
import datetime as D, os, random, re, sys
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(datetime|calendar|time|importlib|__import__)\b", open("board_isodate.py").read()):
    raise SystemExit("X8 FAIL: board_isodate.py may not use datetime, calendar, time or importlib")
import board_isodate as m  # noqa: E402
R = random.Random(19)
start = D.date(1900, 1, 1).toordinal()
for i in range(1500):
    d = D.date.fromordinal(start + R.randrange(73000))
    iy, w, wd = d.isocalendar()
    assert tuple(m.iso_week(d.year, d.month, d.day)) == (iy, w, wd), "iso_week%r = %r, want %r" % ((d.year, d.month, d.day), m.iso_week(d.year, d.month, d.day), (iy, w, wd))
    want = (d.year, d.month, d.day)
    for s in (d.isoformat(), "%04d-W%02d-%d" % (iy, w, wd), "%04d-%03d" % (d.year, d.timetuple().tm_yday), d.strftime("%Y%m%d")):
        assert tuple(m.parse_date(s)) == want, "parse_date(%r) = %r, want %r" % (s, m.parse_date(s), want)
    assert m.weekday(d.year, d.month, d.day) == d.isoweekday()
for bad in ("2023-02-29", "2023-13-01", "2023-00-10", "2021-W53-1", "2020-W54-1", "2021-W10-8", "2023-366", "2024-367", "2023-1-1", "x", "", "2023-02-30"):
    try:
        m.parse_date(bad)
    except ValueError:
        continue
    raise SystemExit("X8 FAIL: parse_date(%r) must raise ValueError" % bad)
print("X8 ok")
