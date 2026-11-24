# Check for large task L1 (board_json.py): must match Python's json module. Run from bench/board_src.
import json, os, random, re, sys
sys.path.insert(0, ".")
src = open("board_json.py").read()
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(json|ast|eval|exec|compile|__import__|importlib|pickle|marshal)\b", src.replace("board_json", "")):
    raise SystemExit("L1 FAIL: board_json.py may not use json, ast, eval, exec, compile, pickle, marshal or importlib")
import board_json as m  # noqa: E402
R = random.Random(7)
CH = 'ab "\\/\n\t\r\b\f\x01\x1fé中😀z'


def gen(d=0):
    k = R.randint(0, 8 if d < 3 else 5)
    if k == 0: return None
    if k == 1: return R.choice([True, False])
    if k == 2: return R.choice([0, -1, 7, 10 ** 20, -123456789])
    if k == 3: return R.choice([0.5, -2.25, 1e-07, 1e21, 3.141592653589793, R.uniform(-1e6, 1e6)])
    if k in (4, 5): return "".join(R.choice(CH) for _ in range(R.randint(0, 8)))
    if k == 6: return [gen(d + 1) for _ in range(R.randint(0, 4))]
    return {"".join(R.choice(CH) for _ in range(R.randint(0, 4))): gen(d + 1) for _ in range(R.randint(0, 4))}


for i in range(400):
    x = gen()
    want = json.dumps(x)
    got = m.dumps(x)
    assert got == want, "dumps(%r)\n got  %r\n want %r" % (x, got, want)
    for s in (want, json.dumps(x, indent=2), json.dumps(x, ensure_ascii=False), " \n" + want + "\t "):
        y = m.loads(s)
        assert y == json.loads(s) and type(y) is type(json.loads(s)), "loads(%r) = %r" % (s, y)
for bad in ("", "{", "[1,]", '{"a":1,}', "tru", '"\\x"', "01", "1.", "[1 2]", '"abc', "1 2", "{'a': 1}", '"\x01"', "-", "[", '{"a" 1}'):
    try:
        m.loads(bad)
    except ValueError:
        continue
    raise SystemExit("L1 FAIL: loads(%r) must raise ValueError" % bad)
print("L1 ok")
