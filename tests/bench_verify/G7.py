# G7 (board_tokenize.py): a Python tokenizer, checked against tokenize. Run from bench/board_src.
import io, os, random, sys, tokenize
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_tokenize.py", ["tokenize", "token", "ast", "parser", "codeop", "keyword"])
import board_tokenize as m  # noqa: E402
R = random.Random(7)
SNIPPETS = [
    "x = 1\n", "if a:\n    b = 2\nelse:\n    c = 3\n", "def f(x, *args, **kw):\n    return x ** 2  # square\n",
    "s = 'it''s' + \"q\\\"uote\"\n", "t = '''multi\nline'''\nu = r'\\d+' + b'bytes' + rb'\\x'\n",
    "n = 1_000 + 0x1F + 0o17 + 0b11 + 1.5e-3 + 2j + .5 + 5.\n", "a = (1,\n     2)\n", "b = [\n    1,  # one\n]\n",
    "c = 1 + \\\n    2\n", "\n\n# only a comment\n\n", "class A:\n    pass\n\n\nx = A()\n", "while x >= 1 and not y != 2:\n    x -= 1\n",
    "d = {'k': v for k, v in z}\n", "e = a @ b // c << 1 >> 2 ** -1\n", "f = lambda: ...\n", "if x:\n  if y:\n    z\n  w\n",
    "with open(p) as f:\n    data = f.read()\n", "x = 1;y = 2\n", "x  =  'tab\there'\n", "@deco\ndef g(): pass\n",
    "try:\n    pass\nexcept E as e:\n    raise\nfinally:\n    pass\n", "async def h():\n    await q\n", "x = 1", "",
    "y = (\n\n)\n", "z = 'a' 'b'\n", "if a:\n    b\n# trailing comment\n", "v = 10if x else 20\n", "w = x[1:2, ::3]\n",
    "u = -x + ~y | z & q ^ r\n", "k = f(a=1, *b)\n", "m = '''\n'''\n", "for i in range(3): print(i)\n",
]
ops = ["+", "-", "*", "/", "%", "==", "<", "(", ")", "[", "]", ",", ":", "."]
for i in range(150):
    words = [R.choice(["a", "b1", "_c", "1", "2.5", "'s'", "\"t\"", "x"]) + R.choice([" ", ""]) for _ in range(R.randint(1, 6))]
    SNIPPETS.append("v%d = %s\n" % (i, " + ".join(w.strip() for w in words)))


def ref(src):
    try:
        return ("ok", [(tokenize.tok_name[t.type], t.string, t.start, t.end) for t in tokenize.generate_tokens(io.StringIO(src).readline)])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return ("error", None)


for src in SNIPPETS + ["s = '''never closed\n", "x = (1,\n", "if a:\n    b\n  c\n"]:
    want = ref(src)
    try:
        got = ("ok", [tuple(t) for t in m.tokens(src)])
    except ValueError:
        got = ("error", None)
    assert got == want, "tokens(%r)\n got  %r\n want %r" % (src, got, want)
print("G7 ok")
