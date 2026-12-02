#!/bin/sh
DMAOS_DIR=$(cd "$(dirname "$0")/.." && pwd)  # this repository
# The 28-task run: T1-T10, W1-W4, L1-L6, X1-X8, added WITHOUT modules. Naming the team at the end makes the board
# share them out itself (automatic balancing). Owner only, as root. Run bench_setup.sh first; the board must be empty.
#   sh tests/bench_board_setup_all.sh A1,A2
cd "${BENCH_ROOT:-/workspace/project}"
TEAM=${1:-A1,A2}
D=$DMAOS_DIR/tests
for v in bench/verify/*.sh; do sh $v >/dev/null 2>&1 && { echo "$v already passes: run bench_setup.sh first."; exit 1; }; done
if ! board status | grep -q "no tasks yet"; then echo "The board is not empty: board admin reset-board --yes"; exit 1; fi
board setting auto_balance on --as owner >/dev/null
board setting agents "" --as owner >/dev/null 2>&1
S=bench/board_src
n=0
add() {  # check id, file, task file, title
  n=$((n + 1))
  board add "$1 $4" --files "$S/$2" --brief "Edit only $S/$2. The task text is below. Check: board try (or sh bench/verify/$1.sh)" \
    --ctx "$D/$3#$1:" --as owner >/dev/null
  board check add T$n "the task's check prints ok" --cmd "sh bench/verify/$1.sh" --as owner >/dev/null
}
add T1 board_cron.py BENCHMARK_TASKS.md "cron parser"
add T2 board_web.py BENCHMARK_TASKS.md "Range header"
add T3 board_extra.py BENCHMARK_TASKS.md "gitignore patterns"
add T4 board_v3.py BENCHMARK_TASKS.md "test output summary"
add T5 dashboard/lib.js BENCHMARK_TASKS.md "topoOrder"
add T6 dashboard/timeline.js BENCHMARK_TASKS.md "timeline"
add T7 board_semver.py BENCHMARK_TASKS.md "semver"
add T8 board_duration.py BENCHMARK_TASKS.md "durations"
add T9 dashboard/csv.js BENCHMARK_TASKS.md "CSV (JS)"
add T10 board_markdown.py BENCHMARK_TASKS.md "Markdown"
add W1 board_slug.py BENCHMARK_TASKS_WARM.md "slugs"
add W2 board_wrap.py BENCHMARK_TASKS_WARM.md "word wrap"
add W3 dashboard/natsort.js BENCHMARK_TASKS_WARM.md "natural sort"
add W4 dashboard/color.js BENCHMARK_TASKS_WARM.md "colours"
add L1 board_json.py BENCHMARK_TASKS_LARGE.md "JSON"
add L2 board_expr.py BENCHMARK_TASKS_LARGE.md "expressions"
add L3 board_codec.py BENCHMARK_TASKS_LARGE.md "codecs"
add L4 board_patch.py BENCHMARK_TASKS_LARGE.md "diffs"
add L5 board_shlex.py BENCHMARK_TASKS_LARGE.md "shell splitting"
add L6 dashboard/qs.js BENCHMARK_TASKS_LARGE.md "query strings"
add X1 board_csvpy.py BENCHMARK_TASKS_XL.md "CSV (Python)"
add X2 board_ip.py BENCHMARK_TASKS_XL.md "IP addresses"
add X3 board_url.py BENCHMARK_TASKS_XL.md "URLs"
add X4 board_frac.py BENCHMARK_TASKS_XL.md "fractions"
add X5 board_stats.py BENCHMARK_TASKS_XL.md "statistics"
add X6 board_template.py BENCHMARK_TASKS_XL.md "templates"
add X7 board_glob.py BENCHMARK_TASKS_XL.md "wildcards"
add X8 board_isodate.py BENCHMARK_TASKS_XL.md "ISO dates"
board setting agents "$TEAM" --as owner >/dev/null
board estimate | grep LOAD
board module list
