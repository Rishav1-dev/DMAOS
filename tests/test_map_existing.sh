#!/bin/sh
# Tests for the code map of a project that had code before the board (board_map.py): code no task made.
# Throwaway boards under /tmp only.   sh tests/test_map_existing.sh
set -u
export BOARD_CLAIM_UNIT=task  # this suite tests single tasks; module claims have their own (test_module_work.sh ...)
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
B="python3 $SRC/board.py"
T=/tmp/board-map-existing-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -40; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -40; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
unset BOARD_AGENT BOARD_VERBOSE BOARD_ACCEPT_UNSIGNED BOARD_ENFORCE BOARD_AUTO_NEXT BOARD_HARDENED BOARD_PEER_USER \
      BOARD_PRESENTED_ID BOARD_RUNNER BOARD_ID_DIR
rm -rf $T; mkdir -p $T/empty $T/out $T/db
P=$T/proj; mkdir -p $P/shop $P/tests $P/node_modules/dep $P/venv/lib $P/.cache $P/vendor/lib $P/web $P/board-out
export BOARD_DB=$T/db/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/empty BOARD_CONTAINER_LOG=$T/log.txt
no "an empty project: the planner hears nothing about existing code" "$($B status --as A1)" "already has code"
rm -rf $T/db; mkdir -p $T/db
export BOARD_ROOT=$P

printf '' > $P/shop/__init__.py
printf 'class Money:\n    def __init__(self, amount):\n        self.amount = amount\n\n    def plus(self, other):\n        return self\n' > $P/shop/money.py
printf 'from shop.money import Money\n\n\nclass Cart:\n    def __init__(self, customer):\n        self.customer = customer\n\n    def add(self, sku, quantity):\n        body_line = 1\n' > $P/shop/cart.py
printf 'from .money import Money\n\n\ndef make_invoice(cart, due):\n    pass\n' > $P/shop/invoice.py
printf 'class Warehouse:\n    def pick(self, sku):\n        pass\n\n\ndef run():\n    pass\n' > $P/shop/stock.py
printf 'def unrelated_thing():\n    pass\n' > $P/shop/unrelated.py
printf 'def settings_thing():\n    pass\n' > $P/shop/settings.py
printf 'from shop.cart import Cart\n\n\ndef test_cart():\n    pass\n' > $P/tests/test_cart.py
printf 'def dep_thing(): pass\n' > $P/node_modules/dep/x.py
printf 'def venv_thing(): pass\n' > $P/venv/lib/x.py
printf 'def cache_thing(): pass\n' > $P/.cache/x.py
printf 'def vendor_thing(): pass\n' > $P/vendor/lib/x.py
printf 'def secret_thing(): pass\n' > $P/shop/my_secrets.py
printf 'def out_thing(): pass\n' > $P/shop/ignored_by_config.py
printf '# Shop\n' > $P/README.md
printf 'export function drawCart(items) {\n  return 1;\n}\n' > $P/web/cart.js
cat > $P/p.txt <<'PLAN'
project: Shop
module A: Coupons | folders: shop/coupons.py, shop/invoice.py
--TA1: coupons | files: shop/coupons.py | size: M | about: takes stock with `Warehouse.pick`
----check: python3 -c "from shop.cart import Cart; print(1)" => 1
--TA2: invoice layout | files: shop/invoice.py | size: M | about: new layout
module B: Settings | folders: shop/settings.py, shop/report.py, shop/other.py
--TB1: settings | files: shop/settings.py | size: S | about: more settings
--TB2: report | files: shop/report.py | size: S | about: reads `shop/settings.py` and `drawCart`
--TB3: other | files: shop/other.py | size: S | about: prints one line
PLAN

echo "== planning on top of existing code"
out=$($B status --as A1)
ok "the planner hears that the project already has code" "$out" "already has code: [0-9]* files.*board map"
out=$($B map --as A1 2>&1)
ok "the planner may read the map before there is a plan" "$out" "^  shop/cart.py -> shop/money.py$"
ok "... under a heading that says what it is" "$out" "^existing code"
ok "... files that use nothing too" "$out" "^  shop/unrelated.py$"
ok "... other languages too" "$out" "^  web/cart.js"
no "... no packages, environments, hidden folders or other people's code" "$out" "node_modules\|venv\|\.cache\|vendor"
no "... no file that may hold secrets" "$out" "my_secrets"
no "... no files that are not code" "$out" "README\|p.txt"
no "... and it does not say there is nothing" "$out" "Nothing to map"
no "other commands still wait for the plan" "$($B next --as A1 2>&1)" "TA1"

$B plan submit p.txt --as A1 >/dev/null; $B plan approve --version 1 --with-checks --as owner >/dev/null

echo "== looking things up"
out=$($B map shop/money.py --as A2)
ok "a file no task made: what it has" "$out" "class Money(amount)"
ok "... marked as existing code" "$out" "^shop/money.py (existing code)"
ok "... and who uses it, tasks' files and others" "$out" "used by: .*shop/cart.py (existing code)"
ok "... with the task of a file that has one" "$out" "used by: .*shop/invoice.py (TA2)"
ok "a name in existing code is found" "$($B map Warehouse --as A2)" "^shop/stock.py:1 (existing code)  class Warehouse"
ok "a method too" "$($B map pick --as A2)" "Warehouse.pick(sku)"
ok "... in other languages" "$($B map drawCart --as A2)" "web/cart.js:1 (existing code)"
ok "secrets are not found by name" "$($B map secret_thing --as A2 2>&1)" "no file, task, module or name"
ok "the whole map has the tasks first" "$($B map --as A2 | grep -n 'TA1 \|^existing code' | head -1)" "TA1"
no "a task's file is not listed a second time" "$($B map --as A2 | sed -n '/^existing code/,$p')" "shop/invoice.py\( ->.*\)*$"

echo "== briefs"
out=$($B claim TA1 --as A2)
ok "the brief shows existing code that a check imports" "$out" "^  shop/cart.py (existing code)"
ok "... with its names and inputs" "$out" "^ *add(sku, quantity)$"
ok "... and code whose name the task gives" "$out" "class Warehouse"
no "... not its bodies" "$out" "body_line"
no "... not code the task has nothing to do with" "$out" "unrelated_thing\|settings_thing"
no "... not tests" "$out" "test_cart"
no "... and no secrets" "$out" "secret"
ok "... files next to its own are named, to look up" "$out" "other code next to it.*shop/unrelated.py"
$B release TA1 --as A2 >/dev/null
out=$($B brief TA2 --as A2)
ok "a task that changes an existing file sees what that file uses" "$out" "^  shop/money.py (existing code)"
no "... not the file itself (the agent opens it)" "$out" "make_invoice(cart"
out=$($B brief TB2 --as A2)
ok "existing code that a waiting task will change is shown, with that task" "$out" "^  shop/settings.py (TB1 will change it)"
ok "... and a name in another language" "$out" "drawCart(items)"
$B claim TB1 --as A2 >/dev/null
out=$($B brief TB2 --as A1)
no "a file someone is changing right now is not shown as it is" "$out" "settings_thing"
ok "... it is named, with its task" "$out" "being changed now.*shop/settings.py (TB1)"
out=$($B brief TB3 --as A1)
no "a task that names nothing gets no signatures" "$out" "class \|(existing code)"

echo "== size"
python3 - "$P" <<'PY'
import os, sys
for d in range(12):
    os.makedirs(os.path.join(sys.argv[1], "big", "d%02d" % d))
    for i in range(60):
        open(os.path.join(sys.argv[1], "big", "d%02d" % d, "m%02d.py" % i), "w").write("def f%d_%d(a): pass\n" % (d, i))
open(os.path.join(sys.argv[1], "shop", "cart.py"), "a").write("".join("\n\ndef extra_%d(first_input, second_input): pass\n" % i for i in range(3000)))
PY
out=$($B map --as A1)
ok "a big project is listed by folder" "$out" "^  big/d03/ (60 files)"
ok "... small enough to read" "$([ ${#out} -lt 12000 ] && echo small)" "^small$"
ok "... and a folder can be looked into" "$($B map big/d03 --as A1)" "^  big/d03/m07.py"
ok "... its files can still be found by name" "$($B map f3_7 --as A1)" "big/d03/m07.py:1 (existing code)"
out=$($B brief TA1 --as A1)
ok "huge existing files cannot fill a brief" "$([ ${#out} -lt 17000 ] && echo small)" "^small$"
ok "... they are named instead" "$out" "more, not shown here (board map FILE): .*shop/cart.py"
cp $P/shop/stock.py $P/shop/cart.py $T/; printf 'class Cart:\n    def add(self, sku): pass\n' > $P/shop/cart.py
out=$(cd $SRC && python3 - "$T" <<'PY'
import sys
sys.argv = ["board.py", "brief", "TA1", "--as", "A1"]
import runpy, time, board_map, board_extra
real = board_extra.read_text
def slow(full):  # a project too big to read in time
    time.sleep(0.02)
    return real(full)
board_extra.read_text = slow
board_map.BRIEF_SECONDS = 1
runpy.run_path("board.py", run_name="__main__")
PY
)
ok "when time runs out, the files the task imports are still there" "$out" "^  shop/cart.py (existing code)"
ok "... with their names" "$out" "^ *add(sku)$"
echo "FAILED CHECKS: $FAILS"
[ $FAILS = 0 ]
