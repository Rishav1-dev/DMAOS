# G6 (board_textwrap.py): text wrapping like textwrap, checked against textwrap. Run from bench/board_src.
import os, random, sys, textwrap
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_textwrap.py", ["textwrap", "pprint"])
import board_textwrap as m  # noqa: E402
R = random.Random(6)
W = ["the", "board", "re-run", "well-known", "x", "supercalifragilistic", "a-b-c", "--flag", "end.", "Mr.", "Done!", "e-mail",
     "1,000", "  ", "\t", "\n", "ok", "hyphen-", "-dash", "longwordwithouthyphens"]
for i in range(1500):
    text = " ".join(R.choice(W) for _ in range(R.randint(0, 25)))
    kw = {"width": R.randint(3, 40)}
    if R.random() < 0.4: kw["initial_indent"] = R.choice(["", "* ", "    ", "> "])
    if R.random() < 0.4: kw["subsequent_indent"] = R.choice(["", "  ", "| "])
    if R.random() < 0.3: kw["break_long_words"] = False
    if R.random() < 0.3: kw["break_on_hyphens"] = False
    if len(kw.get("initial_indent", "")) >= kw["width"] or len(kw.get("subsequent_indent", "")) >= kw["width"]:
        kw["width"] += 6
    want = textwrap.wrap(text, **kw)
    got = m.wrap(text, **kw)
    assert got == want, "wrap(%r, %r)\n got  %r\n want %r" % (text, kw, got, want)
    assert m.fill(text, **kw) == textwrap.fill(text, **kw)
for i in range(300):
    text = " ".join(R.choice(W) for _ in range(R.randint(0, 25)))
    w = R.randint(12, 50)
    assert m.shorten(text, w) == textwrap.shorten(text, w), "shorten(%r, %d) = %r, want %r" % (text, w, m.shorten(text, w), textwrap.shorten(text, w))
for i in range(200):
    lines = [R.choice(["", "    ", "  ", "\t"]) + R.choice(["a", "b c", ""]) for _ in range(R.randint(0, 6))]
    s = "\n".join(lines)
    assert m.dedent(s) == textwrap.dedent(s), "dedent(%r)" % s
    assert m.indent(s, "> ") == textwrap.indent(s, "> "), "indent(%r)" % s
try:
    m.wrap("x", width=0)
except ValueError:
    pass
else:
    raise SystemExit("G6 FAIL: width 0 must raise ValueError")
print("G6 ok")
