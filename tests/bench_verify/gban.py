# Shared rule for the G tasks: the task file may not IMPORT the modules it reimplements (any other word is fine),
# and may not use eval, exec, __import__ or importlib. BENCH_ALLOW_STDLIB=1 is for validating the checks only.
import os, re, sys


def ban(path, modules):
    if os.environ.get("BENCH_ALLOW_STDLIB") == "1":
        return
    src = open(path, encoding="utf-8").read()
    imp = re.search(r"^\s*(?:import|from)\s+(?:%s)\b" % "|".join(re.escape(m) for m in modules), src, re.M)
    dyn = re.search(r"\b(?:eval|exec|__import__)\s*\(|\bimportlib\b", src)
    if imp or dyn:
        raise SystemExit("%s FAIL: %s may not import %s, or use eval, exec, __import__ or importlib" % (
            os.path.basename(sys.argv[0]).split(".")[0], path, ", ".join(modules)))
