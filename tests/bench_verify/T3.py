# Check for benchmark task T3 (path_matches and filter_paths in board_extra.py). Run from bench/board_src: python3 ../verify/T3.py
import sys

sys.path.insert(0, ".")
import board_extra as m  # noqa: E402

pm = m.path_matches
yes = [
    ("*.py", "lib/a.py"), ("*.py", "a.py"), ("lib/*.py", "lib/a.py"), ("lib/**/a.py", "lib/a.py"),
    ("lib/**/a.py", "lib/x/y/a.py"), ("**/test_*.py", "test_a.py"), ("**/test_*.py", "x/y/test_b.py"),
    ("build/", "build/out.js"), ("build/", "src/build/o.js"), ("docs", "docs/a.md"), ("docs", "x/docs/a.md"),
    ("/a.py", "a.py"), ("a?.py", "ab.py"), ("dist/**", "dist/x/y.js"), ("lib/*.py", "lib\\a.py"),
    ("lib/*.py", "./lib/a.py"), ("*.min.js", "ui/app.min.js"), ("a+b(c).txt", "a+b(c).txt"),
]
no = [
    ("*.py", "lib/a.pyc"), ("lib/*.py", "lib/x/a.py"), ("lib/*.py", "src/lib/a.py"), ("build/", "build"),
    ("/a.py", "lib/a.py"), ("a?.py", "abc.py"), ("a?.py", "a/.py"), ("docs", "documents/a.md"),
    ("lib/**/a.py", "lib/x/ba.py"), ("a+b(c).txt", "aab(c).txt"),
]
for p, path in yes:
    assert pm(p, path) is True, "path_matches(%r, %r) should be True" % (p, path)
for p, path in no:
    assert pm(p, path) is False, "path_matches(%r, %r) should be False" % (p, path)

f = m.filter_paths
paths = ["a.py", "lib/b.py", "tests/test_x.py", "tests/test_keep.py", "c.js"]
assert f(["*.py", "!test_*.py", "tests/test_keep.py"], paths) == ["a.py", "lib/b.py", "tests/test_keep.py"]
assert f([], paths) == []
assert f(["!*.py"], paths) == [], "a negation alone selects nothing"
assert f(["*", "!*.js"], paths) == ["a.py", "lib/b.py", "tests/test_x.py", "tests/test_keep.py"]
assert f(["tests/", "!tests/test_x.py", "*.js"], paths) == ["tests/test_keep.py", "c.js"], "input order is kept"
print("T3 ok")
