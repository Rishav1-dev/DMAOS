# G10 (board_normal.py): a normal-distribution class like statistics.NormalDist, checked against it. Run from bench/board_src.
import math, os, random, statistics, sys
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_normal.py", ["statistics", "numpy", "scipy"])
from board_normal import NormalDist as N  # noqa: E402
S = statistics.NormalDist
R = random.Random(10)


def close(a, b, tol=1e-9):
    return math.isclose(a, b, rel_tol=tol, abs_tol=1e-12)


for i in range(500):
    mu, sigma = R.uniform(-50, 50), R.uniform(0.1, 20)
    a, b = N(mu, sigma), S(mu, sigma)
    assert close(a.mean, b.mean) and close(a.stdev, b.stdev) and close(a.variance, b.variance) and close(a.median, b.median) and close(a.mode, b.mode)
    x = R.uniform(mu - 4 * sigma, mu + 4 * sigma)
    assert close(a.pdf(x), b.pdf(x)), "pdf"
    assert close(a.cdf(x), b.cdf(x), 1e-9), "cdf(%r) of N(%r, %r): %r vs %r" % (x, mu, sigma, a.cdf(x), b.cdf(x))
    p = R.uniform(0.0001, 0.9999)
    assert close(a.inv_cdf(p), b.inv_cdf(p), 1e-9), "inv_cdf(%r): %r vs %r" % (p, a.inv_cdf(p), b.inv_cdf(p))
    assert close(a.zscore(x), b.zscore(x)), "zscore"
    n = R.randint(2, 8)
    assert all(close(u, v, 1e-9) for u, v in zip(a.quantiles(n), b.quantiles(n))) and len(a.quantiles(n)) == n - 1, "quantiles"
    mu2, s2 = R.uniform(-50, 50), R.uniform(0.1, 20)
    assert close(a.overlap(N(mu2, s2)), b.overlap(S(mu2, s2)), 1e-7), "overlap"
    k = R.uniform(-3, 3) or 1.0
    for got, want in ((a + k, b + k), (a - k, b - k), (a * k, b * k), (a / k, b / k), (k + a, k + b), (a + N(mu2, s2), b + S(mu2, s2)), (a - N(mu2, s2), b - S(mu2, s2))):
        assert close(got.mean, want.mean) and close(got.stdev, want.stdev), "arithmetic"
    assert (N(mu, sigma) == N(mu, sigma)) and not (N(mu, sigma) == N(mu + 1, sigma))
data = [R.gauss(5, 2) for _ in range(50)]
fa, fb = N.from_samples(data), S.from_samples(data)
assert close(fa.mean, fb.mean) and close(fa.stdev, fb.stdev), "from_samples"
for bad in (lambda: N(0, -1), lambda: N(0, 0).pdf(0), lambda: N(0, 1).inv_cdf(0), lambda: N(0, 1).inv_cdf(1), lambda: N.from_samples([1])):
    try:
        bad()
    except ValueError:
        continue
    raise SystemExit("G10 FAIL: bad input must raise ValueError")
print("G10 ok")
