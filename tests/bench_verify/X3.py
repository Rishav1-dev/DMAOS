# Check for large task X3 (board_url.py): must match Python's urllib.parse. Run from bench/board_src.
import os, random, re, sys, urllib.parse as U
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(urllib|importlib|__import__)\b|^\s*(import|from)\s+http\b", open("board_url.py").read(), re.M):
    raise SystemExit("X3 FAIL: board_url.py may not use urllib or importlib, or import http")
import board_url as m  # noqa: E402
R = random.Random(4)
S = ["http", "https", "", "ftp", "git+ssh", "HTTP"]
N = ["", "example.com", "user:pw@host:8080", "[::1]:80", "a.b.c", "h:"]
PA = ["", "/", "/a/b", "a/b", "/%7Euser", "/x;y", "//double"]
Q = ["", "q=1", "a=b&c", "x?y"]
F = ["", "top", "x#y"]
for i in range(600):
    parts = (R.choice(S), R.choice(N), R.choice(PA), R.choice(Q), R.choice(F))
    url = U.urlunsplit(parts)
    assert m.urlunsplit(parts) == url, "urlunsplit(%r) = %r, want %r" % (parts, m.urlunsplit(parts), url)
    want = tuple(U.urlsplit(url))
    assert tuple(m.urlsplit(url)) == want, "urlsplit(%r) = %r, want %r" % (url, tuple(m.urlsplit(url)), want)
for i in range(400):
    s = "".join(R.choice(["a", " ", "/", "?", "&", "=", "é", "~", "%", "+", "中", "😀", "-", "_", ".", "!", "*", "'"]) for _ in range(R.randint(0, 8)))
    for safe in ("/", ""):
        assert m.quote(s, safe=safe) == U.quote(s, safe=safe), "quote(%r, safe=%r)" % (s, safe)
    assert m.unquote(U.quote(s)) == s
for s in ("%zz", "%4", "a%20b", "%E4%B8%AD", "%e4%b8", "100%"):
    assert m.unquote(s) == U.unquote(s), "unquote(%r) = %r, want %r" % (s, m.unquote(s), U.unquote(s))
print("X3 ok")
