#!/bin/sh
DMAOS_DIR=$(cd "$(dirname "$0")/.." && pwd)  # this repository
# Puts the ten benchmark tasks on the live board in three balanced modules (each mixes big and small tasks). Owner only,
# as root. Run bench_setup.sh first. The board must be empty (if not: board admin reset-board --yes).
#   sh tests/bench_board_setup.sh
cd "${BENCH_ROOT:-/workspace/project}"
for n in 1 2 3 4 5 6 7 8 9 10; do
  if sh bench/verify/T$n.sh >/dev/null 2>&1; then
    echo "T$n already passes: bench/ still holds an earlier run's code. Run bench_setup.sh first."
    exit 1
  fi
done
if ! board status | grep -q "no tasks yet"; then
  echo "The board is not empty. Save its numbers and reset it first:"
  echo "  board usage --json > bench/results/usage-before-reset.json; board admin reset-board --yes"
  exit 1
fi
S=bench/board_src
board module add M1 --paths $S/board_v3.py,$S/board_semver.py,$S/dashboard/lib.js --as owner >/dev/null
board module add M2 --paths $S/board_markdown.py,$S/board_extra.py,$S/dashboard/timeline.js --as owner >/dev/null
board module add M3 --paths $S/board_cron.py,$S/board_web.py,$S/board_duration.py,$S/dashboard/csv.js --as owner >/dev/null
board module assign A1 M1 --as owner >/dev/null
board module assign A2 M2 --as owner >/dev/null
board module assign A3 M3 --as owner >/dev/null
add() {  # title, module, file, task number (the board numbers tasks in this order: T1 to T10)
  board add "$1" --module $2 --files "$S/$3" --brief "Edit only $S/$3. The task text is below. Check: sh bench/verify/T$4.sh" \
    --ctx "$DMAOS_DIR/tests/BENCHMARK_TASKS.md#T$4:" --as owner >/dev/null
}
add "T1 cron parser" M3 board_cron.py 1
add "T2 Range header parsing" M3 board_web.py 2
add "T3 gitignore patterns" M2 board_extra.py 3
add "T4 test output summary" M1 board_v3.py 4
add "T5 topoOrder" M1 dashboard/lib.js 5
add "T6 agent timeline" M2 dashboard/timeline.js 6
add "T7 semver ranges" M1 board_semver.py 7
add "T8 durations" M3 board_duration.py 8
add "T9 CSV" M3 dashboard/csv.js 9
add "T10 Markdown renderer" M2 board_markdown.py 10
for n in 1 2 3 4 5 6 7 8 9 10; do board check add T$n "the task's check prints ok" --cmd "sh bench/verify/T$n.sh" --as owner >/dev/null; done
board status
board module list
