#!/bin/sh
# board_v3.py is only the wiring; its work lives in part files small enough to read (board_who, board_backup,
# board_status, board_flow, board_checks, board_review, board_rounds). Moving code between files must never leave a
# name behind, so every board file is checked for names it uses but does not define or import.
#   sh tests/test_parts.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -20; FAILS=$((FAILS+1)); fi; }

PARTS="board_who board_backup board_status board_flow board_checks board_review board_rounds board_early board_runtest board_fresh board_again board_map board_langs"

echo "== the part files"
missing=""
for p in $PARTS; do [ -f "$SRC/$p.py" ] || missing="$missing $p.py"; done
ok "every part file exists" "missing:${missing:- none}" "^missing: none$"
v3=$(wc -l < "$SRC/board_v3.py")
ok "board_v3.py is only the wiring (450 lines at most; now $v3)" "$([ "$v3" -le 450 ] && echo small)" "^small$"
big=""
for p in $PARTS; do [ -f "$SRC/$p.py" ] && [ "$(wc -l < "$SRC/$p.py")" -gt 700 ] && big="$big $p.py"; done
ok "no part file is over 700 lines" "too big:${big:- none}" "^too big: none$"

echo "== every name a board file uses is defined or imported there"
out=$(cd "$SRC" && python3 -I - board*.py <<'PY'
import ast, builtins, sys
def bound(node):
    """Names a function (or the module) binds anywhere inside it, nested scopes included (lenient on purpose)."""
    names = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            names.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.arg):
            names.add(n.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            names.update(n.names)
    return names
bad = []
for path in sys.argv[1:]:
    tree = ast.parse(open(path).read(), path)
    known = bound(tree) | set(dir(builtins)) | {"__file__", "__name__", "__doc__"}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in known:
            bad.append("%s:%d %s" % (path, n.lineno, n.id))
for b in bad:
    print(b)
print("unknown names: %d" % len(bad))
PY
)
ok "no board file uses a name it does not define or import" "$out" "^unknown names: 0$"

echo "== the names other files call on board_v3 are still there"
out=$(cd "$SRC" && python3 -I - board*.py <<'PY'
import re, sys
sys.path.insert(0, ".")
import board_v3
used = set()
for path in sys.argv[1:]:
    if path != "board_v3.py":
        used |= {m for pair in re.findall(r"\bv3\(\)\.(\w+)|\bv3\.(\w+)", open(path).read()) for m in pair if m}
gone = sorted(n for n in used if not hasattr(board_v3, n))
print("used: %d, missing: %s" % (len(used), " ".join(gone) or "none"))
PY
)
ok "every v3.X other files use exists" "$out" "missing: none$"

echo "$FAILS failed"
[ "$FAILS" -eq 0 ]
