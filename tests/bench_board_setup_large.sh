#!/bin/sh
DMAOS_DIR=$(cd "$(dirname "$0")/.." && pwd)  # this repository
# Puts the six large benchmark tasks on the live board: two modules of about equal size
# (A1: L1 JSON, L5 shell splitting, L6 query strings; A2: L4 diffs, L2 expressions, L3 codecs).
# Owner only, as root. Run bench_setup.sh first. The board must be empty (if not: board admin reset-board --yes).
#   sh tests/bench_board_setup_large.sh
cd "${BENCH_ROOT:-/workspace/project}"
for n in 1 2 3 4 5 6; do
  if sh bench/verify/L$n.sh >/dev/null 2>&1; then echo "L$n already passes: run bench_setup.sh first."; exit 1; fi
done
if ! board status | grep -q "no tasks yet"; then echo "The board is not empty: board admin reset-board --yes"; exit 1; fi
S=bench/board_src
board module add M1 --paths $S/board_json.py,$S/board_shlex.py,$S/dashboard/qs.js --as owner >/dev/null
board module add M2 --paths $S/board_patch.py,$S/board_expr.py,$S/board_codec.py --as owner >/dev/null
board module assign A1 M1 --as owner >/dev/null
board module assign A2 M2 --as owner >/dev/null
add() {
  board add "$1" --module $2 --files "$S/$3" --brief "Edit only $S/$3. The task text is below. Check: sh bench/verify/L$4.sh" \
    --ctx "$DMAOS_DIR/tests/BENCHMARK_TASKS_LARGE.md#L$4:" --as owner >/dev/null
}
add "L1 JSON" M1 board_json.py 1
add "L2 expressions" M2 board_expr.py 2
add "L3 codecs" M2 board_codec.py 3
add "L4 diffs" M2 board_patch.py 4
add "L5 shell splitting" M1 board_shlex.py 5
add "L6 query strings" M1 dashboard/qs.js 6
for n in 1 2 3 4 5 6; do board check add T$n "the task's check prints ok" --cmd "sh bench/verify/L$n.sh" --as owner >/dev/null; done
board status
