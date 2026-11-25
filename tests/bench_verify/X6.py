# Check for large task X6 (board_template.py): must match Python's string.Template. Run from bench/board_src.
import os, random, re, sys
from string import Template
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\bTemplate\b|\bimport string\b|\bfrom string\b|importlib|__import__", open("board_template.py").read()):
    raise SystemExit("X6 FAIL: board_template.py may not use string.Template or importlib")
import board_template as m  # noqa: E402
R = random.Random(15)
P = ["hi ", "$name", "${name}", "$$", "$x1", "${x1}y", "$_u", "$", "$1", "${", "${bad", "${ name}", "text", "$name!", "$$name", "${}"]
MAP = {"name": "Ann", "x1": "7", "_u": "u"}
for i in range(800):
    tpl = "".join(R.choice(P) for _ in range(R.randint(0, 5)))
    mp = dict(R.sample(sorted(MAP.items()), R.randint(0, 3)))
    for fn in ("substitute", "safe_substitute"):
        try:
            want = ("ok", getattr(Template(tpl), fn)(mp))
        except KeyError:
            want = ("key", None)
        except ValueError:
            want = ("value", None)
        try:
            got = ("ok", getattr(m, fn)(tpl, mp))
        except KeyError:
            got = ("key", None)
        except ValueError:
            got = ("value", None)
        assert got == want, "%s(%r, %r) = %r, want %r" % (fn, tpl, mp, got, want)
print("X6 ok")
