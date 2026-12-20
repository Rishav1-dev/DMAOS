#!/bin/sh
# Tests for the run test (board_runtest.py): the board loads and starts a task's code together with the project before any
# review; a plan needs no checks for it. Throwaway boards under /tmp only.
#   sh tests/test_run_test.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -40; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -40; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR BOARD_SECS_PER_UNIT BOARD_SPLIT_MIN_SECONDS BOARD_SPLIT_FACTOR
sql() { python3 -c "import sqlite3, sys; c = sqlite3.connect('$T/db/b.db'); print('\n'.join('|'.join(map(str, r)) for r in c.execute(sys.argv[1]))); c.commit()" "$1"; }
st() { sql "SELECT id || ' ' || status || ' ' || COALESCE(owner,'-') FROM tasks WHERE id='$1'"; }
new() {  # new NAME : a planned board without any check, TA1 taken by A1
  T=/tmp/board-runtest-tests/$1; rm -rf "$T"; mkdir -p "$T/proj/shop" "$T/out" "$T/db"
  export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
  $B status --as A1 >/dev/null; $B status --as A2 >/dev/null
  $B setting claim_unit module --as owner >/dev/null; $B setting fresh_review off --as owner >/dev/null
  cat > $T/proj/p.txt <<'PLAN'
project: Shop
module A: Base | folders: shop/base.py, shop/__init__.py
--TA1: base | files: shop/base.py, shop/__init__.py | size: M
module B: Pay | folders: shop/pay.py, shop/__main__.py
--TB1: pay | files: shop/pay.py, shop/__main__.py | needs: TA1 | size: M
module C: Web | folders: web/
--TC1: web | files: web/app.js, web/data.json, web/run.sh | size: M
PLAN
  PLAN_OUT=$($B plan submit p.txt --as A1); $B plan approve --version 1 --as owner >/dev/null
  mkdir -p $T/proj/web; : > $T/proj/shop/__init__.py
  $B claim TA1 --as A1 >/dev/null
}
base() { printf '%b' "$1" > $T/proj/shop/base.py; }
sub() { $B submit TA1 --as A1 --result r 2>&1; }

echo "== code that does not run never reaches a review"
new one
ok "a plan without any check is fine" "$PLAN_OUT" "^PLAN v1 from A1"
base 'def price(n):\n    return n * 10\n  x = 1\n'
out=$(sub)
ok "bad syntax is refused at submit" "$out" "shop/base.py does not load: IndentationError"
ok "... with the line" "$out" "shop/base.py:3"
ok "... and nothing was submitted" "$(st TA1)" "^TA1 claimed A1$"
no "... it is not called a wrong check" "$out" "check dispute"
base 'from decimal import Decimal\nZERO = Decimall(0)\n'
ok "a name that does not exist is refused" "$(sub)" "NameError: name 'Decimall' is not defined (at shop/base.py:2)"
base 'from shop.money import Money\n'
ok "an import of project code that is not there is refused" "$(sub)" "does not load: ModuleNotFoundError: No module named 'shop.money'"
base 'from shop import nothing\n'
ok "... so is a name a project file does not have" "$(sub)" "does not load: ImportError"
base 'import requestz\n\n\ndef price(n):\n    return n * 10\n'
out=$(sub)
ok "a package that is not installed is a note, not a mistake" "$out" "note: shop/base.py needs the package requestz"
ok "... the work is submitted" "$(st TA1)" "^TA1 review A1$"

echo "== what may only be the machine does not block"
new two
base 'import os\nKEY = os.environ["SHOP_KEY"]\n'
ok "a missing environment variable is a note" "$(sub)" "note: shop/base.py stopped here, maybe only on this machine: KeyError"
ok "... submitted" "$(st TA1)" "^TA1 review A1$"
new three
base 'import sys\nprint("hello")\nif __name__ == "__main__":\n    name = input("name? ")\n    print(name)\n'
out=$(sub)
ok "a program that asks for input starts" "$out" "run test PASS: 2 files load together with the project; its program starts"
new four
base 'import time\nif __name__ == "__main__":\n    while True:\n        time.sleep(1)\n'
ok "a program that keeps running starts" "$(sub)" "its program starts"

echo "== the program is started, with main"
new five
base 'def price(n):\n    return n * 10\n'
out=$(sub)
ok "a good file passes" "$out" "run test PASS: 2 files load together with the project"
out=$($B test TA1 --as A2 2>&1)
ok "the reviewer sees the run test" "$out" "run test PASS"
ok "... and is told to try the code on an example" "$out" "Try it"
$B pass TA1 --close --as A2 --example "from shop.base import price; print(price(2)) => 20" >/dev/null 2>&1
$B claim TB1 --as A2 >/dev/null 2>&1
printf 'from shop.base import price\n\n\ndef due(n):\n    return price(n) + 1\n' > $T/proj/shop/pay.py
printf 'import sys\nfrom shop.pay import due\n\n\ndef main():\n    print(du(2))\n    return 0\n\n\nif __name__ == "__main__":\n    sys.exit(main())\n' > $T/proj/shop/__main__.py
out=$($B submit TB1 --as A2 --result r 2>&1)
ok "a program that crashes as it starts is refused" "$out" "shop/__main__.py does not start: NameError: name 'du' is not defined"
ok "... nothing submitted" "$(st TB1)" "^TB1 claimed A2$"
sed -i 's/du(2)/due(2)/; s/return 0/return 2/' $T/proj/shop/__main__.py
out=$($B submit TB1 --as A2 --result r 2>&1)
ok "a program that stops with a usage error did start" "$out" "its program starts"
no "... and starting it leaves nothing in the project" "$(find $T/proj -name __pycache__)" "pycache"
ok "... submitted" "$(st TB1)" "^TB1 review A2$"

echo "== other languages: syntax"
$B claim TC1 --as A1 >/dev/null 2>&1; [ "$(st TC1)" = "TC1 claimed A1" ] || { $B pass TB1 --close --as A1 --example "from shop.pay import due; print(due(1)) => 11" --example "python3 -m shop => !21" >/dev/null 2>&1; $B claim TC1 --as A1 >/dev/null 2>&1; }
printf 'function a( { return 1 }\n' > $T/proj/web/app.js; printf '{"a": 1,}\n' > $T/proj/web/data.json; printf 'if true; then\n  echo x\n' > $T/proj/web/run.sh
out=$($B submit TC1 --as A1 --result r 2>&1)
ok "bad JSON is refused" "$out" "web/data.json has bad syntax"
ok "... a bad shell script too" "$out" "web/run.sh has bad syntax"
if command -v node >/dev/null; then ok "... and bad JavaScript" "$out" "web/app.js has bad syntax"; fi
printf 'import fs from "fs";\nexport const a = 1;\n' > $T/proj/web/app.js; printf '{"a": 1}\n' > $T/proj/web/data.json; printf 'if true; then\n  echo x\nfi\n' > $T/proj/web/run.sh
$B submit TC1 --as A1 --result r >/dev/null 2>&1
ok "a JavaScript module is fine" "$(st TC1)" "^TC1 review A1$"

echo "== written early: the run test comes once the need has passed"
new six
$B claim TB1 --as A2 >/dev/null 2>&1
printf 'from shop.base import cost\n' > $T/proj/shop/pay.py; printf 'import shop.pay\n' > $T/proj/shop/__main__.py
out=$($B submit TB1 --as A2 --result r 2>&1)
ok "a module written early waits without a run test" "$out" "WRITTEN TB1"
base 'def price(n):\n    return n * 10\n'
sub >/dev/null; $B release TC1 --as A2 >/dev/null 2>&1; $B test TA1 --as A2 >/dev/null 2>&1
out=$($B pass TA1 --close --as A2 --example "from shop.base import price; print(price(2)) => 20" 2>&1)
ok "... and goes back when it does not run with what was built" "$out" "TB1 (by A2) waited for TA1.*goes back to A2"
ok "... its author sees why" "$out" "cannot import name 'cost'"

echo "== where a file finds its imports"
new names
mkdir -p $T/proj/shop; rm -f $T/proj/shop/__init__.py; base 'def price(n):\n    return n * 10\n'; mv $T/proj/shop/base.py $T/proj/shop/shop.py
R() { (cd $T/proj && python3 -c "import sys; sys.path.insert(0, '$SRC'); import board_runtest as b; print(b.ONE)" > $T/one.py && python3 -c "$(cat $T/one.py)" "$1" load 2>&1); }
ok "a file with the name of its folder loads (no __init__.py)" "$(R shop/shop.py)" "RUNTEST ok"
printf 'import price_list\n' > $T/proj/shop/run.py; printf 'X = 1\n' > $T/proj/shop/price_list.py
ok "... and a script finds the file next to it" "$(R shop/run.py)" "RUNTEST ok"

echo "== a pass needs the reviewer's own examples"
new proof
base 'def price(n):\n    return n * 11\n'
sub >/dev/null
out=$($B test TA1 --as A2 2>&1)
ok "the review asks for examples" "$out" "a pass needs 1 example, run by the board"
ok "... and shows where they go" "$out" '--example "CODE => RESULT" --wait'
out=$($B pass TA1 --close --as A2 2>&1)
ok "a pass without one is refused" "$out" "needs 1 example that you worked out from the spec (you gave 0)"
ok "... still under review" "$(st TA1)" "^TA1 testing A1$"
ok "an example without a result is refused" "$($B pass TA1 --close --as A2 --example 'from shop.base import price; print(price(1))' 2>&1)" "says no result"
ok "one that does not use the reviewed code too" "$($B pass TA1 --close --as A2 --example 'print(20) => 20' 2>&1)" "does not use the reviewed code"
out=$($B pass TA1 --close --as A2 --example 'from shop.base import price; print(price(2)) => 20' 2>&1)
ok "an example that comes out differently stops the pass" "$out" "did not pass: an example came out differently"
ok "... and shows both results" "$out" "got: 22"
ok "... nothing passed" "$(st TA1)" "^TA1 testing A1$"
$B fail TA1 --as A2 --reason "price is times 10" >/dev/null 2>&1
ok "the reviewer can fail it without any example" "$(st TA1)" "^TA1 \(todo\|claimed\)"
$B release TC1 --as A1 >/dev/null 2>&1; $B release TC1 --as A2 >/dev/null 2>&1; $B claim TA1 --as A1 >/dev/null 2>&1
base 'def price(n):\n    if n < 0:\n        raise ValueError("below zero")\n    return n * 10\n'
sub >/dev/null; $B test TA1 --as A2 >/dev/null 2>&1
out=$($B pass TA1 --close --as A2 --example "from shop.base import price; print(price(2)) => 20" --example "from shop.base import price; price(-1) => !ValueError" 2>&1)
ok "good examples pass it" "$out" "examples: 2 of 2 came out as you said"
ok "... done" "$(st TA1)" "^TA1 done"
echo "== one example for each code file of the module"
new files
sql "UPDATE tasks SET files='[\"shop/base.py\", \"shop/a.py\", \"shop/b.py\", \"shop/c.py\", \"shop/d.py\", \"shop/__init__.py\"]' WHERE id='TA1'" >/dev/null
for f in a b c d; do echo "X = '$f'" > $T/proj/shop/$f.py; done; base 'P = 1\n'; sub >/dev/null
ok "five files ask for five" "$($B test TA1 --as A2 2>&1)" "a pass needs 5 examples, one for each code file"
E1='from shop import base; print(base.P) => 1'; E2='from shop import a; print(a.X) => a'; E3='from shop import b; print(b.X) => b'; E4='from shop import c; print(c.X) => c'
ok "three are not enough" "$($B pass TA1 --close --as A2 --example "$E1" --example "$E2" --example "$E3" 2>&1)" "needs 5 examples.*you gave 3"
out=$($B pass TA1 --close --as A2 --example "$E1" --example "$E2" --example "$E3" --example "$E4" --example 'from shop import c; print(len(c.X)) => 1' 2>&1)
ok "a file that no example uses is named" "$out" "no example uses shop/d.py"
ok "... still under review" "$(st TA1)" "^TA1 testing"
ok "one for each file passes" "$($B pass TA1 --close --as A2 --example "$E1" --example "$E2" --example "$E3" --example "$E4" --example 'from shop import d; print(d.X) => d' 2>&1)" "examples: 5 of 5"
new stake
$B claim TB1 --as A2 >/dev/null 2>&1; printf 'from shop.base import price\n' > $T/proj/shop/pay.py; printf 'import shop.pay\n' > $T/proj/shop/__main__.py
$B submit TB1 --as A2 --result r >/dev/null 2>&1
base 'def price(n):\n    return n * 10\n'; sub >/dev/null
$B release TC1 --as A2 >/dev/null 2>&1
ok "a reviewer whose own module waits for this one is told so" "$($B test TA1 --as A2 2>&1)" "Your own TB1 builds on this"
ok "the owner can switch examples off" "$($B setting review_example off --as owner; $B pass TA1 --close --as A2 2>&1)" "PASSED TA1"

echo "== the setting and the planner's rules"
new seven
ok "the owner can switch it off" "$($B setting run_test off --as owner)" "^run_test = off"
base 'def price(n:\n'
no "... then nothing is loaded" "$(sub)" "run test"
no "the format asks for no worked-out examples" "$($B plan format --as A1)" "2 or 3 examples\|----try"
ok "... it says the board runs the code itself" "$($B plan format --as A1)" "No checks and no test files"
T=/tmp/board-runtest-tests/eight; rm -rf "$T"; mkdir -p "$T/proj" "$T/out" "$T/db"
export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt
$B status --as A1 >/dev/null
printf 'project: P\nmodule A: X | folders: a/\n--TA1: a | files: a/a.py | size: M\n----check: python3 -c "print(1)" => 1\n' > $T/proj/p.txt
$B plan submit p.txt --as A1 >/dev/null
ok "approving without --with-checks says loudly that the checks will not run" "$($B plan approve --version 1 --as owner)" "1 checks left as drafts: THEY WILL NOT RUN"
echo "FAILED CHECKS: $FAILS"; [ "$FAILS" = 0 ]
