# Check for benchmark task T8 (board_duration.py). Run from bench/board_src: python3 ../verify/T8.py
import sys

sys.path.insert(0, ".")
import board_duration as m  # noqa: E402

P = m.parse_duration
cases = [("90s", 90), ("1h30m", 5400), ("2d 3h", 183600), ("1.5h", 5400), ("250ms", 0.25), ("1H 2M 3S", 3723),
         (" 10m ", 600), ("1m30h", 108060), ("1d2h3m4s5ms", 93784.005), ("PT1H30M", 5400), ("P1DT2H", 93600),
         ("PT0.5S", 0.5), ("pt45s", 45), ("P2D", 172800)]
for text, want in cases:
    got = P(text)
    assert abs(got - want) < 1e-9, "parse_duration(%r) = %r, want %r" % (text, got, want)
for bad in ("", "abc", "45", "-5s", "1h1h", "5x", "1h 30", "PT", "P", "h", "1..5h", "P1H", "PT1D", "1h-30m", "ms"):
    try:
        P(bad)
    except ValueError:
        continue
    raise SystemExit("T8 FAIL: no ValueError for %r" % bad)

F = m.format_duration
for secs, want in ((0, "0s"), (59, "59s"), (3723, "1h 2m 3s"), (93600, "1d 2h"), (90061, "1d 1h 1m 1s"),
                   (5400.4, "1h 30m"), (0.6, "1s"), (86400 * 3, "3d"), (60, "1m")):
    assert F(secs) == want, "format_duration(%r) = %r, want %r" % (secs, F(secs), want)
for bad in (-1, "5", None):
    try:
        F(bad)
    except ValueError:
        continue
    raise SystemExit("T8 FAIL: format_duration must raise ValueError for %r" % (bad,))
for text in ("1d 2h", "3h 4m 5s", "59s"):
    assert F(P(text)) == text, "round trip of %r" % text
print("T8 ok")
