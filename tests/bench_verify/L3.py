# Check for large task L3 (board_codec.py): must match Python's base64 module. Run from bench/board_src.
import base64, os, random, re, sys
sys.path.insert(0, ".")
src = open("board_codec.py").read()
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(base64|binascii|codecs|__import__|importlib)\b", src):
    raise SystemExit("L3 FAIL: board_codec.py may not use base64, binascii, codecs or importlib")
import board_codec as m  # noqa: E402
R = random.Random(5)
pairs = [(m.b64encode, m.b64decode, base64.b64encode, lambda s: base64.b64decode(s, validate=True)),
         (m.b64url_encode, m.b64url_decode, base64.urlsafe_b64encode, base64.urlsafe_b64decode),
         (m.b32encode, m.b32decode, base64.b32encode, base64.b32decode)]
for i in range(400):
    data = bytes(R.randrange(256) for _ in range(R.randint(0, 40)))
    for enc, dec, renc, rdec in pairs:
        want = renc(data).decode()
        got = enc(data)
        assert got == want, "%s(%r) = %r, want %r" % (enc.__name__, data, got, want)
        assert dec(want) == data, "%s(%r) did not give the bytes back" % (dec.__name__, want)
for dec, bad in [(m.b64decode, "abc"), (m.b64decode, "@@@@"), (m.b64decode, "ab c="), (m.b64decode, "a==="), (m.b64decode, "ab=c"),
                 (m.b64url_decode, "ab+/"), (m.b32decode, "MFRGG"), (m.b32decode, "mfrgg==="), (m.b32decode, "MFRGG1==")]:
    try:
        dec(bad)
    except ValueError:
        continue
    raise SystemExit("L3 FAIL: %s(%r) must raise ValueError" % (dec.__name__, bad))
print("L3 ok")
