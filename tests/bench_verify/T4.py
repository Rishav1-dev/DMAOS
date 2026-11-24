# Check for benchmark task T4 (summarize_test_output in board_v3.py). Run from bench/board_src: python3 ../verify/T4.py
import sys

sys.path.insert(0, ".")
import board_v3 as m  # noqa: E402

S = m.summarize_test_output

PYTEST = """============================= test session starts ==============================
platform linux -- Python 3.11.2, pytest-8.3.3, pluggy-1.5.0
rootdir: /work
collected 14 items

tests/test_a.py ..F.                                                     [ 28%]
tests/test_b.py .F..sE....                                               [100%]

=================================== FAILURES ===================================
__________________________________ test_three __________________________________

    def test_three():
>       assert add(1, 2) == 4
E       assert 3 == 4

tests/test_a.py:12: AssertionError
_______________________________ TestB.test_parse _______________________________

self = <test_b.TestB object at 0x7f00>

    def test_parse(self):
>       helper()

tests/test_b.py:30:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

    def helper():
>       raise ValueError("bad")
E       ValueError: bad

tests/test_b.py:41: ValueError
==================================== ERRORS ====================================
__________________________ ERROR at setup of test_db ___________________________

    @pytest.fixture
    def db():
>       raise RuntimeError("no db")
E       RuntimeError: no db

tests/conftest.py:8: RuntimeError
=========================== short test summary info ============================
FAILED tests/test_a.py::test_three - assert 3 == 4
FAILED tests/test_b.py::TestB::test_parse - ValueError: bad
ERROR tests/test_b.py::test_db - RuntimeError: no db
======= 2 failed, 10 passed, 1 skipped, 3 warnings, 1 error in 3.21s (0:00:03) ========
"""
want = {"tool": "pytest", "passed": 10, "failed": 2, "errors": 1, "skipped": 1, "seconds": 3.21, "failures": [
    {"test": "tests/test_a.py::test_three", "kind": "failed", "file": "tests/test_a.py", "line": 12},
    {"test": "tests/test_b.py::TestB::test_parse", "kind": "failed", "file": "tests/test_b.py", "line": 41},
    {"test": "tests/test_b.py::test_db", "kind": "error", "file": "tests/test_b.py", "line": None},
]}
got = S(PYTEST)
assert got == want, "pytest output:\n got  %r\n want %r" % (got, want)

got = S("collected 5 items\n\ntests/test_c.py .....  [100%]\n\n============================== 5 passed in 0.12s ===============================\n")
assert got == {"tool": "pytest", "passed": 5, "failed": 0, "errors": 0, "skipped": 0, "seconds": 0.12, "failures": []}, got

UNITTEST = """..F.Es
======================================================================
ERROR: test_load (tests.test_io.IOTests.test_load)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/work/tests/test_io.py", line 22, in test_load
    data = load("x")
  File "/work/lib/io.py", line 5, in load
    raise OSError("missing")
OSError: missing

======================================================================
FAIL: test_sum (tests.test_math.MathTests.test_sum)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/work/tests/test_math.py", line 9, in test_sum
    self.assertEqual(sum([1, 2]), 4)
AssertionError: 3 != 4

----------------------------------------------------------------------
Ran 6 tests in 0.004s

FAILED (failures=1, errors=1, skipped=1)
"""
want = {"tool": "unittest", "passed": 3, "failed": 1, "errors": 1, "skipped": 1, "seconds": 0.004, "failures": [
    {"test": "test_load (tests.test_io.IOTests.test_load)", "kind": "error", "file": "/work/lib/io.py", "line": 5},
    {"test": "test_sum (tests.test_math.MathTests.test_sum)", "kind": "failed", "file": "/work/tests/test_math.py", "line": 9},
]}
got = S(UNITTEST)
assert got == want, "unittest output:\n got  %r\n want %r" % (got, want)

got = S("...s\n----------------------------------------------------------------------\nRan 4 tests in 0.001s\n\nOK (skipped=1)\n")
assert got == {"tool": "unittest", "passed": 3, "failed": 0, "errors": 0, "skipped": 1, "seconds": 0.001, "failures": []}, got

for text in ("", "hello world\n", "make: *** [all] Error 2\n"):
    got = S(text)
    assert got == {"tool": None, "passed": 0, "failed": 0, "errors": 0, "skipped": 0, "seconds": None, "failures": []}, got
print("T4 ok")
