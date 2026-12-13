#!/bin/sh
# The board's extension files add behaviour through the named hooks in board.py (add_hook / set_hook), never by
# swapping out a function of board.py or board_extra.py. This keeps board.py the one place that shows what runs.
#   sh tests/test_hooks.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -20; FAILS=$((FAILS+1)); fi; }

echo "== no file swaps out a function of board.py or board_extra.py"
out=$(cd "$SRC" && python3 -I - board_*.py <<'EOF'
import ast, sys
LINKS = {"core", "v3"}  # module links (plan.core = core) are wiring, not swaps
bad = []
for path in sys.argv[1:]:
    tree = ast.parse(open(path).read(), path)
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        flat = []
        for t in targets:
            flat += list(t.elts) if isinstance(t, (ast.Tuple, ast.List)) else [t]
        for t in flat:
            if (isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id in ("core", "extra")
                    and t.attr not in LINKS):
                bad.append("%s:%d %s.%s" % (path, t.lineno, t.value.id, t.attr))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr" and node.args
                and isinstance(node.args[0], ast.Name) and node.args[0].id in ("core", "extra")):
            bad.append("%s:%d setattr(%s, ...)" % (path, node.lineno, node.args[0].id))
for b in bad:
    print(b)
print("swaps: %d" % len(bad))
EOF
)
ok "no swaps of board.py or board_extra.py functions" "$out" "^swaps: 0$"

echo "== board.py lists its hooks"
out=$(cd "$SRC" && python3 -I -c "
import sys; sys.path.insert(0, '.')
import board
print(sorted(board.HOOKS))")
ok "the hook names are listed in one place" "$out" "event_text"

echo
echo "FAILED CHECKS: $FAILS"
[ "$FAILS" -eq 0 ]
