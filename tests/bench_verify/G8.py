# G8 (board_b85.py): Ascii85 and Base85, checked against base64. Run from bench/board_src.
import base64, os, random, sys
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_b85.py", ["base64", "binascii", "codecs"])
import board_b85 as m  # noqa: E402
R = random.Random(8)
for i in range(800):
    data = bytes(R.choice([0, 0, 0, 32, R.randrange(256)]) for _ in range(R.randint(0, 40)))
    for name, enc, dec in (("a85", base64.a85encode, base64.a85decode), ("b85", base64.b85encode, base64.b85decode)):
        pad = R.random() < 0.3
        kw = {"pad": pad}
        if name == "a85" and R.random() < 0.3: kw["foldspaces"] = True
        if name == "a85" and R.random() < 0.3: kw["adobe"] = True
        want = enc(data, **kw)
        got = getattr(m, name + "encode")(data, **kw)
        assert got == want, "%sencode(%r, %r) = %r, want %r" % (name, data, kw, got, want)
        dkw = {k: v for k, v in kw.items() if k in ("foldspaces", "adobe")}
        assert getattr(m, name + "decode")(want, **dkw) == dec(want, **dkw), "%sdecode(%r)" % (name, want)
for name, bad in (("a85", b"v"), ("a85", b"s8W-\x7f"), ("b85", b"|NsC0~")):
    try:
        getattr(m, name + "decode")(bad)
    except ValueError:
        continue
    raise SystemExit("G8 FAIL: %sdecode(%r) must raise ValueError" % (name, bad))
print("G8 ok")
