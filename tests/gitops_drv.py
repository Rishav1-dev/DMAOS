"""Test driver for setup/gitops.py: python3 tests/gitops_drv.py CONF FUNC ARGS... (prints the result or ERROR: ...)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "setup"))
import gitops as g  # noqa: E402

c = g.load(sys.argv[1])
fn, args = sys.argv[2], sys.argv[3:]
try:
    if fn == "safe_read":
        r = g.safe_read(c, args[0])
        print("NONE" if r is None else r.decode())
    elif fn == "expand":
        print(" ".join(g.expand(c, args)))
    elif fn == "build":
        print(g.build_test_copy(c, args[1:], args[0]))
    elif fn == "work":
        print(g.fresh_work_dir(c, args[0]))
    elif fn == "end":
        g.end_test(c, args[0])
    elif fn == "hold":
        print(json.dumps(g.hold(c, args[0], args[1:]), sort_keys=True))
    elif fn == "changed":
        print(" ".join(g.changed_since_hold(c, args[0])))
    elif fn == "drop":
        g.drop_held(c, args[0])
    elif fn == "hits":
        print(" ".join(g.sensitive_hits(args[1:], json.loads(args[0]))))
    elif fn == "push":
        print(json.dumps(g.commit_push(c, args[0], args[1]), sort_keys=True))
    elif fn == "sync":
        print(g.sync_shared(c, args[0]))
    else:
        print("unknown function " + fn)
except g.GitopsError as e:
    print("ERROR: %s" % e)
