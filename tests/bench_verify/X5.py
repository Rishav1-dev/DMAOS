# Check for large task X5 (board_stats.py): must match Python's statistics module. Run from bench/board_src.
import math, os, random, re, statistics as S, sys
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(statistics|numpy|importlib|__import__)\b", open("board_stats.py").read()):
    raise SystemExit("X5 FAIL: board_stats.py may not use statistics, numpy or importlib")
import board_stats as m  # noqa: E402
R = random.Random(12)


def close(a, b):
    return a == b or (isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12))


for i in range(600):
    data = [R.choice([R.randint(-20, 20), round(R.uniform(-100, 100), 3)]) for _ in range(R.randint(1, 15))]
    for name in ("mean", "median", "median_low", "median_high", "mode", "pstdev", "pvariance"):
        want, got = getattr(S, name)(data), getattr(m, name)(data)
        assert close(got, want), "%s(%r) = %r, want %r" % (name, data, got, want)
    if len(data) >= 2:
        for name in ("stdev", "variance"):
            want, got = getattr(S, name)(data), getattr(m, name)(data)
            assert close(got, want), "%s(%r) = %r, want %r" % (name, data, got, want)
        n = R.randint(2, 6)
        want, got = S.quantiles(data, n=n), m.quantiles(data, n=n)
        assert len(got) == len(want) and all(close(x, y) for x, y in zip(got, want)), "quantiles(%r, n=%d) = %r, want %r" % (data, n, got, want)
for fn, arg in (("mean", []), ("median", []), ("mode", []), ("stdev", [1]), ("variance", [5]), ("quantiles", [1])):
    try:
        getattr(m, fn)(arg)
    except ValueError:
        continue
    raise SystemExit("X5 FAIL: %s(%r) must raise ValueError" % (fn, arg))
print("X5 ok")
