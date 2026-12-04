#!/bin/sh
DMAOS_DIR=$(cd "$(dirname "$0")/.." && pwd)  # this repository
# The G run: G1-G10 added WITHOUT modules; naming the team makes the board share them out itself.
# Owner only, as root. Run bench_setup.sh first; the board must be empty.
#   sh tests/bench_board_setup_g.sh A1,A2
cd "${BENCH_ROOT:-/workspace/project}"
TEAM=${1:-A1,A2}
D=$DMAOS_DIR/tests
for n in 1 2 3 4 5 6 7 8 9 10; do sh bench/verify/G$n.sh >/dev/null 2>&1 && { echo "G$n already passes: run bench_setup.sh first."; exit 1; }; done
if ! board status | grep -q "no tasks yet"; then echo "The board is not empty: board admin reset-board --yes"; exit 1; fi
board setting auto_balance on --as owner >/dev/null
S=bench/board_src
n=0
add() {  # check id, file, title
  n=$((n + 1))
  board add "$1 $3" --files "$S/$2" --brief "Edit only $S/$2. The task text is below. The board runs its check at submit." \
    --ctx "$D/BENCHMARK_TASKS_G.md#$1:" --as owner >/dev/null
  board check add T$n "the task's check prints ok" --cmd "sh bench/verify/$1.sh" --as owner >/dev/null
}
add G1 board_inflate.py "DEFLATE"
add G2 board_regex.py "regex engine"
add G3 board_toml.py "TOML parser"
add G4 board_struct.py "binary packing"
add G5 board_sha.py "SHA-256"
add G6 board_textwrap.py "text wrapping"
add G7 board_tokenize.py "tokenizer"
add G8 board_b85.py "Base85"
add G9 board_cal.py "calendars"
add G10 board_normal.py "normal distribution"
board setting agents "$TEAM" --as owner >/dev/null
board estimate | grep LOAD
