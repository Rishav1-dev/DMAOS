# Check for task P4 (p4_b85.py, p4_qp.py, p4_crc.py): must match base64, binascii and zlib. Run from bench/board_src.
import base64, binascii, os, random, re, sys, zlib
sys.path.insert(0, ".")
STRICT = os.environ.get("BENCH_ALLOW_STDLIB") != "1"
for path, words in (("p4_b85.py", "base64|binascii"), ("p4_qp.py", "binascii|quopri|email"), ("p4_crc.py", "zlib|binascii")):
    if STRICT and re.search(r"\b(%s|importlib|__import__)\b" % words, open(path, encoding="utf-8").read()):
        raise SystemExit("P4 FAIL: %s may not use %s or importlib" % (path, words.replace("|", ", ")))
import p4_b85 as B  # noqa: E402
import p4_qp as Q  # noqa: E402
import p4_crc as C  # noqa: E402

R = random.Random(404)


def call(f, *a, **k):
    try:
        return f(*a, **k)
    except (ValueError, TypeError) as e:
        return type(e).__name__


def same(name, got, want, *args):
    if got != want:
        raise SystemExit("P4 FAIL: %s%r\n  got  %r\n  want %r" % (name, args, got, want))


def data():
    k = R.random()
    n = R.choice([0, 1, 2, 3, 4, 5, 7, 8, 13, 50, 120])
    if k < .3:
        return bytes(R.randrange(256) for _ in range(n))
    if k < .5:
        return b"\x00" * n + b" " * R.randint(0, 9)
    return bytes(R.choice(b"ab \t=\r\n.\xe9\xff_-") for _ in range(n)) + R.choice([b"", b" ", b"\t", b"\n", b"\r\n", b" \n"])


for i in range(3000):
    d = data()
    k = dict(foldspaces=R.random() < .3, wrapcol=R.choice([0, 0, 1, 5, 10, 76]), pad=R.random() < .3, adobe=R.random() < .3)
    e = base64.a85encode(d, **k)
    same("a85encode", B.a85encode(d, **k), e, d, k)
    dk = dict(foldspaces=k["foldspaces"], adobe=k["adobe"])
    same("a85decode", call(B.a85decode, e, **dk), call(base64.a85decode, e, **dk), e, dk)
    junk = bytes(R.choice(b"!!uuz~>< \n<~vw" + bytes(range(33, 118))) for _ in range(R.randint(0, 12)))
    if R.random() < .5:
        junk = b"<~" + junk + b"~>"
    same("a85decode", call(B.a85decode, junk, adobe=dk["adobe"]), call(base64.a85decode, junk, adobe=dk["adobe"]), junk)
    p = R.random() < .3
    e = base64.b85encode(d, pad=p)
    same("b85encode", B.b85encode(d, pad=p), e, d, p)
    same("b85decode", call(B.b85decode, e), call(base64.b85decode, e), e)
    junk = bytes(R.choice(b"0123456789ABCabc!#$%&()*+-;<=>?@^_`{|}~ \"'") for _ in range(R.randint(0, 12)))
    same("b85decode", call(B.b85decode, junk), call(base64.b85decode, junk), junk)

for i in range(4000):
    d = data()
    if R.random() < .3:
        d = d * R.randint(1, 4)
    qt, hd = R.random() < .3, R.random() < .3
    e = binascii.b2a_qp(d, qt, True, hd)
    same("encode", Q.encode(d, qt, hd), e, d, qt, hd)
    same("decode", Q.decode(e, hd), binascii.a2b_qp(e, hd), e, hd)
    junk = bytes(R.choice(b"=AF0z9 \t\r\n_x=") for _ in range(R.randint(0, 20)))
    same("decode", Q.decode(junk, hd), binascii.a2b_qp(junk, hd), junk, hd)

for i in range(3000):
    d = data() * R.randint(1, 30)
    v = R.choice([0, 1, R.randrange(2 ** 32)])
    same("crc32", C.crc32(d, v), zlib.crc32(d, v), d, v)
    same("crc32", C.crc32(d), zlib.crc32(d), d)
    v = R.choice([1, 0, R.randrange(2 ** 32)])
    same("adler32", C.adler32(d, v), zlib.adler32(d, v), d, v)
    same("adler32", C.adler32(d), zlib.adler32(d), d)
    v = R.randrange(2 ** 16)
    same("crc_hqx", C.crc_hqx(d, v), binascii.crc_hqx(d, v), d, v)
print("P4 ok")
