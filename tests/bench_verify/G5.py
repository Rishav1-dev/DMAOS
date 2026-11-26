# G5 (board_sha.py): SHA-256, HMAC-SHA256 and PBKDF2-HMAC-SHA256, checked against hashlib and hmac. Run from bench/board_src.
import hashlib, hmac, os, random, sys
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_sha.py", ["hashlib", "hmac", "_sha256", "_hashlib", "secrets", "ssl", "crypt"])
import board_sha as m  # noqa: E402
R = random.Random(5)
for n in list(range(0, 130)) + [1000, 4096, 10007]:
    data = bytes(R.randrange(256) for _ in range(n))
    assert m.sha256(data) == hashlib.sha256(data).hexdigest(), "sha256 of %d bytes" % n
    assert m.sha256_digest(data) == hashlib.sha256(data).digest()
for i in range(150):
    key = bytes(R.randrange(256) for _ in range(R.choice([0, 5, 32, 64, 65, 100])))
    msg = bytes(R.randrange(256) for _ in range(R.randint(0, 200)))
    assert m.hmac_sha256(key, msg) == hmac.new(key, msg, "sha256").hexdigest(), "hmac with a %d-byte key" % len(key)
for i in range(30):
    pw, salt = bytes(R.randrange(256) for _ in range(R.randint(0, 20))), bytes(R.randrange(256) for _ in range(R.randint(0, 16)))
    it, dk = R.randint(1, 40), R.choice([None, 1, 16, 32, 33, 70])
    assert m.pbkdf2_hmac_sha256(pw, salt, it, dk) == hashlib.pbkdf2_hmac("sha256", pw, salt, it, dk), "pbkdf2 it=%d dklen=%r" % (it, dk)
for bad in (lambda: m.sha256("text"), lambda: m.pbkdf2_hmac_sha256(b"p", b"s", 0), lambda: m.pbkdf2_hmac_sha256(b"p", b"s", 1, 0)):
    try:
        bad()
    except (ValueError, TypeError):
        continue
    raise SystemExit("G5 FAIL: bad input must raise ValueError or TypeError")
print("G5 ok")
