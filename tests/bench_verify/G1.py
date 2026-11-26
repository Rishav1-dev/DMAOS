# G1 (board_inflate.py): a DEFLATE decompressor, checked against zlib. Run from bench/board_src.
import os, random, sys, zlib
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_inflate.py", ["zlib", "gzip", "zipfile", "bz2", "lzma", "shutil", "tarfile"])
import board_inflate as m  # noqa: E402
R = random.Random(1)
WORDS = [b"the ", b"board ", b"agent ", b"task ", b"\n", b"aaaa", b"0123", b"review ", b"x"]
for i in range(150):
    k = R.randint(0, 3)
    if k == 0: data = bytes(R.randrange(256) for _ in range(R.randint(0, 3000)))
    elif k == 1: data = b"".join(R.choice(WORDS) for _ in range(R.randint(0, 3000)))
    elif k == 2: data = bytes([R.randrange(4)]) * R.randint(0, 40000)
    else: data = b"".join(R.choice(WORDS) + bytes([R.randrange(256)]) for _ in range(R.randint(0, 800)))
    level = R.randint(0, 9)
    c = zlib.compressobj(level, zlib.DEFLATED, -15, R.randint(1, 9), R.choice([0, 1, 2, 3, 4]))
    raw = c.compress(data) + c.flush()
    assert m.inflate(raw) == data, "inflate failed: level %d, %d bytes" % (level, len(data))
    assert m.zlib_decompress(zlib.compress(data, level)) == data, "zlib_decompress failed: level %d" % level
good = zlib.compress(b"hello hello hello", 9)
for bad in (good[:-1] + bytes([good[-1] ^ 1]), good[:5], b"\x78\x9c\xff\xff", bytes([good[0] ^ 0x10]) + good[1:], b""):
    try:
        m.zlib_decompress(bad)
    except ValueError:
        continue
    raise SystemExit("G1 FAIL: zlib_decompress(%r) must raise ValueError" % bad)
try:
    m.inflate(zlib.compress(b"abc" * 100)[2:-4][:-3])
except ValueError:
    pass
else:
    raise SystemExit("G1 FAIL: a truncated stream must raise ValueError")
print("G1 ok")
