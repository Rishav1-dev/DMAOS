# Check for task P5 (p5_ini.py, p5_addr.py): must match configparser and email.utils. Run from bench/board_src.
import configparser, email.utils, os, random, re, sys
sys.path.insert(0, ".")
STRICT = os.environ.get("BENCH_ALLOW_STDLIB") != "1"
for path, words in (("p5_ini.py", "configparser"), ("p5_addr.py", "email")):
    if STRICT and re.search(r"\b(%s|importlib|__import__)\b" % words, open(path, encoding="utf-8").read()):
        raise SystemExit("P5 FAIL: %s may not use %s or importlib" % (path, words))
import p5_ini as I  # noqa: E402
import p5_addr as A  # noqa: E402

R = random.Random(505)


def want_ini(text):
    cp = configparser.ConfigParser()
    try:
        cp.read_string(text)
        out = {s: dict(cp.items(s)) for s in cp.sections()}
        if cp.defaults():
            out["DEFAULT"] = dict(cp.defaults())
        return out
    except configparser.Error:
        return "ValueError"


def got_ini(text):
    try:
        return I.read(text)
    except ValueError:
        return "ValueError"


KEYS = ["name", "Path", "home dir", "x", "value", "Port", "a_b"]
VALS = ["1", "hello world", "%(name)s/sub", "%(home dir)s", "100%%", "%(nope)s", "50%", "", "yes", "a = b", "x: y",
        "%(x)s and %(name)s", "  spaced  ", "%(Path)s"]


def ini():
    lines = []
    if R.random() < .1:
        lines.append(R.choice(KEYS) + " = " + R.choice(VALS))  # before any section
    secs = R.sample(["DEFAULT", "main", "Main", "server", "paths", "a b"], R.randint(1, 4))
    if R.random() < .08:
        secs.append(secs[0])  # duplicate section
    for s in secs:
        lines.append(R.choice(["", "# comment", "; note", "   "]))
        lines.append("[%s]" % s)
        keys = [R.choice(KEYS) for _ in range(R.randint(0, 4))]
        if len(set(k.lower() for k in keys)) < len(keys) and R.random() < .7:
            keys = list(dict.fromkeys(k.lower() for k in keys))  # usually no duplicate option
        for k in keys:
            lines.append(k + R.choice([" = ", "=", ": ", " : "]) + R.choice(VALS))
            if R.random() < .2:
                lines.append(R.choice(["    more", "\tline two", "  %(name)s"]))
                if R.random() < .3:
                    lines.append("")
                    lines.append("    after blank")
            if R.random() < .05:
                lines.append("bad line without delimiter")
            if R.random() < .1:
                lines.append(R.choice(["# c", "; c", "  # indented comment"]))
    return "\n".join(lines) + R.choice(["", "\n"])


for i in range(5000):
    t = ini()
    got, want = got_ini(t), want_ini(t)
    if got != want:
        raise SystemExit("P5 FAIL: read(%r)\n  got  %r\n  want %r" % (t, got, want))

NAMES = ["", "Ann", "Ann Lee", '"Lee, Ann"', '"quoted \\"x\\""', "(comment)", "Bob (the builder)", "a.b", "J. R.",
         '"x@y"', "<", ">", "@", ",", ";", ":", "Group:"]
ADDRS = ["a@b.c", "ann@example.com", "<ann@example.com>", "bob", "@x", "x@", "a@b@c", "first.last@sub.dom.org",
         "<>", "<a@b.c", "a@[1.2.3.4]", '"odd local"@x.y', "a@b.c (note)", "a.@b", ".a@b"]


def addr():
    k = R.random()
    if k < .4:
        return R.choice(NAMES) + " " + R.choice(ADDRS)
    if k < .55:
        return R.choice(NAMES) + " <" + R.choice(ADDRS).strip("<>") + ">"
    if k < .65:
        return "Team: " + ", ".join(R.choice(ADDRS) for _ in range(R.randint(0, 3))) + ";"
    return "".join(R.choice(NAMES + ADDRS + [" ", ",", '"', "\\", "(", ")"]) for _ in range(R.randint(1, 5)))


def call(f, *a):
    try:
        return f(*a)
    except Exception as e:  # noqa: BLE001  email.utils may raise; the copy must raise the same type
        return type(e).__name__


for i in range(5000):
    t = addr()
    got, want = call(A.parseaddr, t), call(email.utils.parseaddr, t)
    if got != want:
        raise SystemExit("P5 FAIL: parseaddr(%r)\n  got  %r\n  want %r" % (t, got, want))
    fields = [addr() for _ in range(R.randint(0, 3))]
    got, want = call(A.getaddresses, fields), call(email.utils.getaddresses, fields)
    if got != want:
        raise SystemExit("P5 FAIL: getaddresses(%r)\n  got  %r\n  want %r" % (fields, got, want))
    pair = (R.choice(["", "Ann", "Lee, Ann", 'a "b" c', "x\\y", "Dr. No", "a(b)", "plain name", "x@y"]),
            R.choice(["a@b.c", "ann@example.com", "", "x"]))
    got, want = call(A.formataddr, pair), call(email.utils.formataddr, pair)
    if got != want:
        raise SystemExit("P5 FAIL: formataddr(%r)\n  got  %r\n  want %r" % (pair, got, want))
print("P5 ok")
