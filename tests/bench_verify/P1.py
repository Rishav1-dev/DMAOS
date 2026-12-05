# Check for task P1 (p1_wrap.py, p1_pretty.py): must match textwrap and pprint. Run from bench/board_src.
import os, pprint, random, re, signal, sys, textwrap
sys.path.insert(0, ".")
STRICT = os.environ.get("BENCH_ALLOW_STDLIB") != "1"


def banned(path, words):
    if STRICT and re.search(r"\b(%s)\b" % "|".join(words), open(path, encoding="utf-8").read()):
        raise SystemExit("P1 FAIL: %s may not use %s" % (path, ", ".join(words)))


banned("p1_wrap.py", ["textwrap", "importlib", "__import__"])
banned("p1_pretty.py", ["pprint", "reprlib", "importlib", "__import__"])
import p1_wrap as W  # noqa: E402
import p1_pretty as P  # noqa: E402

R = random.Random(101)


class Hang(Exception):
    pass


def _alarm(*_):
    raise Hang()


signal.signal(signal.SIGALRM, _alarm)


def call(f, *a, **k):
    try:
        return f(*a, **k)
    except ValueError:
        return "ValueError"


def lib(f, *a, **k):
    """The library's answer, or SKIP: textwrap itself never returns on a few inputs (a whitespace-only text narrower
    than its indent), and those cases say nothing about the copy."""
    signal.alarm(2)
    try:
        return call(f, *a, **k)
    except Hang:
        return SKIP
    finally:
        signal.alarm(0)


SKIP = object()


def same(name, got, want, *args):
    if got != want:
        raise SystemExit("P1 FAIL: %s%r\n  got  %r\n  want %r" % (name, args, got, want))


WORDS = ["a", "an", "the", "word", "longerword", "hyphen-ated", "well-known-fact", "x" * 25, "end.", "Mr.", "e.g.",
         "tab\tbed", "multi\nline", "--", "-dash", "dash-", "a-b-c-d-e-f", "ok?", "yes!", "Dr. Who", "q\"uote\"."]


def text():
    if R.random() < 0.05:
        return R.choice(["", " ", "\n", "\t \n"])
    return "".join(R.choice(WORDS) + R.choice([" ", " ", "  ", "\t", "\n", " "]) for _ in range(R.randint(1, 40)))


def opts():
    o = {}
    if R.random() < .3:
        o["initial_indent"] = R.choice(["", "* ", "    ", "> "])
    if R.random() < .3:
        o["subsequent_indent"] = R.choice(["", "  ", "| "])
    for k in ("expand_tabs", "replace_whitespace", "fix_sentence_endings", "break_long_words", "drop_whitespace",
              "break_on_hyphens"):
        if R.random() < .3:
            o[k] = R.random() < .5
    if R.random() < .2:
        o["tabsize"] = R.choice([1, 2, 4, 8])
    if R.random() < .25:
        o["max_lines"] = R.randint(1, 4)
        if R.random() < .5:
            o["placeholder"] = R.choice([" [...]", "...", " ~", ""])
    return o


for i in range(2000):
    t, w, o = text(), R.choice([1, 3, 5, 8, 12, 20, 30, 45, 70]), opts()
    want = lib(textwrap.wrap, t, w, **o)
    if want is SKIP:
        continue
    same("wrap", call(W.wrap, t, w, **o), want, t, w, o)
    if i % 3 == 0:
        same("fill", call(W.fill, t, w, **o), lib(textwrap.fill, t, w, **o), t, w, o)
    if i % 2 == 0:
        o2 = {k: v for k, v in o.items() if k != "max_lines"}
        want = lib(textwrap.shorten, t, w, **o2)
        if want is not SKIP:
            same("shorten", call(W.shorten, t, w, **o2), want, t, w, o2)
for i in range(600):
    lines = []
    for _ in range(R.randint(0, 8)):
        lines.append(R.choice(["", " ", "    ", "\t", "  \t", "        "]) + R.choice(["", "x", "code()", "a b", "   "]))
    t = R.choice(["\n", "\r\n", "\n"]).join(lines) + R.choice(["", "\n"])
    same("dedent", W.dedent(t), textwrap.dedent(t), t)
    pre = R.choice(["", "> ", "\t", "# "])
    pred = R.choice([None, lambda s: s.startswith("a"), lambda s: True])
    same("indent", W.indent(t, pre, pred), textwrap.indent(t, pre, pred), t, pre)


def obj(d=0):
    if d > 3 or R.random() < .35:
        return R.choice([R.randint(-10 ** R.randint(0, 12), 10 ** R.randint(0, 12)), R.random() * 10 ** R.randint(-3, 8),
                         "s" * R.randint(0, 5), "words and more words " * R.randint(0, 6), b"by" * R.randint(0, 30),
                         b"\x00\xffbytes\n" * R.randint(0, 6), None, True, False, "", 0.0, -1.5, 10 ** 20])
    kind, n = R.choice(["list", "tuple", "dict", "set", "frozenset"]), R.randint(0, 6)
    if kind == "list":
        return [obj(d + 1) for _ in range(n)]
    if kind == "tuple":
        return tuple(obj(d + 1) for _ in range(n))
    if kind == "dict":
        return {R.choice(["k", "key", "a" * R.randint(1, 9), "zz"]) + str(R.randint(0, 99)): obj(d + 1) for _ in range(n)}
    items = [R.randint(-999, 999) for _ in range(n)] if R.random() < .5 else ["s%d" % R.randint(0, 99) for _ in range(n)]
    return set(items) if kind == "set" else frozenset(items)


for i in range(1200):
    o = obj()
    k = dict(indent=R.choice([1, 2, 4]), width=R.choice([10, 20, 40, 60, 80]), depth=R.choice([None, None, 1, 2, 3]),
             compact=R.random() < .3, sort_dicts=R.random() < .8, underscore_numbers=R.random() < .2)
    same("pformat", P.pformat(o, **k), pprint.pformat(o, **k), o, k)
print("P1 ok")
