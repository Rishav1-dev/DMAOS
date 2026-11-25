# Check for large task X2 (board_ip.py): must match Python's ipaddress module. Run from bench/board_src.
import ipaddress, os, random, re, sys
sys.path.insert(0, ".")
if os.environ.get("BENCH_ALLOW_STDLIB") != "1" and re.search(r"\b(ipaddress|socket|importlib|__import__)\b", open("board_ip.py").read()):
    raise SystemExit("X2 FAIL: board_ip.py may not use ipaddress, socket or importlib")
import board_ip as m  # noqa: E402
R = random.Random(8)


def v6():
    h = [R.choice([0, 0, 0, 1, 0xff, 0xabcd, R.randrange(65536)]) for _ in range(8)]
    return ipaddress.IPv6Address(":".join("%x" % x for x in h))


for i in range(500):
    a4 = ipaddress.IPv4Address(R.randrange(2 ** 32))
    a6 = v6()
    for a in (a4, a6):
        for form in (str(a), a.exploded, a.exploded.upper()):
            assert m.normalize(form) == str(a), "normalize(%r) = %r, want %r" % (form, m.normalize(form), str(a))
    for a, bits in ((a4, 32), (a6, 128)):
        p = R.randint(0, bits)
        cidr = "%s/%d" % (a, p)
        net = ipaddress.ip_network(cidr, strict=False)
        assert m.network(cidr, strict=False) == (str(net.network_address), p, net.num_addresses), "network(%r)" % cidr
        if a != net.network_address:
            try:
                m.network(cidr)
            except ValueError:
                pass
            else:
                raise SystemExit("X2 FAIL: network(%r) has host bits set and must raise ValueError" % cidr)
        inside = net.network_address + R.randrange(net.num_addresses) if net.num_addresses > 1 else net.network_address
        assert m.contains(str(net), str(inside)) is True
        other = v6() if bits == 128 else ipaddress.IPv4Address(R.randrange(2 ** 32))
        assert m.contains(str(net), str(other)) is (other in net)
for bad in ("1.2.3", "256.1.1.1", "1.2.3.4.5", "01.2.3.4", "::1::", "12345::", "g::1", "1.2.3.4/33", "::/129", "", "1:2:3:4:5:6:7:8:9"):
    try:
        if "/" in bad:
            m.network(bad)
        else:
            m.normalize(bad)
    except ValueError:
        continue
    raise SystemExit("X2 FAIL: %r must raise ValueError" % bad)
print("X2 ok")
