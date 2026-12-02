#!/bin/sh
DMAOS_DIR=$(cd "$(dirname "$0")/.." && pwd)  # this repository
# Puts the four warm-benchmark tasks on the live board: two modules, one per agent (A1: W1 + W4, A2: W2 + W3).
# Owner only, as root. Run bench_setup.sh first. The board must be empty (if not: board admin reset-board --yes).
#   sh tests/bench_board_setup_warm.sh
cd "${BENCH_ROOT:-/workspace/project}"
for n in 1 2 3 4; do
  if sh bench/verify/W$n.sh >/dev/null 2>&1; then echo "W$n already passes: run bench_setup.sh first."; exit 1; fi
done
if ! board status | grep -q "no tasks yet"; then echo "The board is not empty: board admin reset-board --yes"; exit 1; fi
S=bench/board_src
board module add M1 --paths $S/board_slug.py,$S/dashboard/color.js --as owner >/dev/null
board module add M2 --paths $S/board_wrap.py,$S/dashboard/natsort.js --as owner >/dev/null
board module assign A1 M1 --as owner >/dev/null
board module assign A2 M2 --as owner >/dev/null
add() {
  board add "$1" --module $2 --files "$S/$3" --brief "Edit only $S/$3. The task text is below. Check: sh bench/verify/W$4.sh" \
    --ctx "$DMAOS_DIR/tests/BENCHMARK_TASKS_WARM.md#W$4:" --as owner >/dev/null
}
add "W1 slugs" M1 board_slug.py 1
add "W2 word wrap" M2 board_wrap.py 2
add "W3 natural sort" M2 dashboard/natsort.js 3
add "W4 colours" M1 dashboard/color.js 4
for n in 1 2 3 4; do board check add T$n "the task's check prints ok" --cmd "sh bench/verify/W$n.sh" --as owner >/dev/null; done
board status
