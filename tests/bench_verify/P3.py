# Check for task P3 (p3_strftime.py, p3_parse.py): must match datetime's strftime and strptime. Run from bench/board_src.
import os, random, re, sys
from datetime import datetime, timedelta
sys.path.insert(0, ".")
STRICT = os.environ.get("BENCH_ALLOW_STDLIB") != "1"
for path in ("p3_strftime.py", "p3_parse.py"):
    if STRICT and re.search(r"\b(datetime|time|calendar|_strptime|locale|importlib|__import__)\b",
                            open(path, encoding="utf-8").read()):
        raise SystemExit("P3 FAIL: %s may not use datetime, time, calendar, _strptime, locale or importlib" % path)
import p3_strftime as F  # noqa: E402
import p3_parse as P  # noqa: E402

R = random.Random(303)
OUT = "aAwdbBmyYHIpMSfjUWGuV%"
LIT = ["-", " ", ":", "T", "x", "/", ".", ", ", "", "", ""]


def when():
    d = datetime(1001, 1, 1) + timedelta(days=R.randint(0, 3265000), seconds=R.randint(0, 86399),
                                         microseconds=R.choice([0, R.randint(0, 999999)]))
    if R.random() < .3:  # around new year, where %G %V %U %W are easy to get wrong
        d = datetime(R.randint(1001, 9998), 1, 1, d.hour, d.minute, d.second, d.microsecond) + timedelta(days=R.randint(-7, 7))
    return d


for i in range(6000):
    d = when()
    fmt = "".join(R.choice(LIT) + "%" + R.choice(OUT) for _ in range(R.randint(1, 6))) + R.choice(LIT)
    want = d.strftime(fmt)
    got = F.strftime(fmt, d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond)
    if got != want:
        raise SystemExit("P3 FAIL: strftime(%r, %s)\n  got  %r\n  want %r" % (fmt, d.isoformat(), got, want))

IN = ["%Y", "%y", "%m", "%d", "%H", "%I", "%p", "%M", "%S", "%f", "%b", "%B", "%a", "%A", "%j", "%%"]


def strp(text, fmt):
    try:
        d = datetime.strptime(text, fmt)
        return (d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond)
    except ValueError:
        return "ValueError"


def mine(text, fmt):
    try:
        return tuple(P.parse(text, fmt))
    except ValueError:
        return "ValueError"


for i in range(6000):
    d = when()
    fmt = "".join(R.choice(LIT) + x for x in R.sample(IN, R.randint(1, 6))) + R.choice(LIT)  # no directive twice
    text = d.strftime(fmt)
    r = R.random()
    if r < .15:  # numbers without leading zeros
        text = re.sub(r"\b0(\d)", r"\1", text)
    elif r < .25:
        text = text.upper() if R.random() < .5 else text.lower()
    elif r < .35:
        text = re.sub(r" ", "   ", text)
    elif r < .5 and text:  # damage it
        k = R.randrange(len(text))
        text = text[:k] + R.choice(["9", "x", "", " ", "13", "32"]) + text[k + 1:]
    elif r < .55:
        text += R.choice(["x", " ", "0"])
    got, want = mine(text, fmt), strp(text, fmt)
    if got != want:
        raise SystemExit("P3 FAIL: parse(%r, %r)\n  got  %r\n  want %r" % (text, fmt, got, want))
print("P3 ok")
