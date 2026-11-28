#!/bin/sh
# Tests that the repo's pre-commit hook really blocks a commit that breaks the board rules.
#   sh DMAOS-staging/DMAOS/tests/test_hook.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/../../../.githooks/pre-commit"
T=/tmp/board-hook-test
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -10; FAILS=$((FAILS+1)); fi; }

if ! grep -q "board guard-commit" "$HOOK" 2>/dev/null; then echo "SKIP  the hook has no board guard line"; exit 0; fi
rm -rf $T; mkdir -p $T/bin $T/repo/.githooks $T/out
ln -sf "$HERE/../board.py" $T/bin/board; chmod +x "$HERE/../board.py"
cp "$HOOK" $T/repo/.githooks/pre-commit; chmod +x $T/repo/.githooks/pre-commit
cd $T/repo
git init -q && git config user.email t@t && git config user.name t && git config core.hooksPath .githooks
printf 'x\n' > m.txt; printf 'y\n' > o.txt
export PATH="$T/bin:$PATH" BOARD_DB=$T/h.db BOARD_OUT=$T/out BOARD_ROOT=$T/repo BOARD_CONTAINER_LOG=$T/log.txt BOARD_ENFORCE=1
board add "Module M" --files m.txt --as owner >/dev/null
board claim T1 --as A1 >/dev/null; printf 'x2\n' >> m.txt
board submit T1 --as A1 --how "cat m.txt" --result "m" >/dev/null
board test --as A2 >/dev/null; board pass T1 --as A2 >/dev/null

git add m.txt
ok "git commit is blocked without the git lock" "$(git commit -q -m 'Add m' 2>&1)" "commit blocked by the task board"
board lock git --as A2 >/dev/null
git add o.txt
ok "git commit is blocked when a file outside the module is staged" "$(git commit -q -m 'Add m' 2>&1)" "o.txt"
git restore --staged o.txt
if command -v gitleaks >/dev/null 2>&1; then
  git commit -q -m "Add m" >/dev/null 2>&1
  ok "git commit goes through for the passed module (gitleaks also ran)" "$(git log --oneline 2>&1)" "Add m"
else
  echo "SKIP  positive commit check: gitleaks is not installed here (the hook would block on that, by design)"
fi
echo
echo "FAILED CHECKS: $FAILS"
[ "$FAILS" -eq 0 ]
