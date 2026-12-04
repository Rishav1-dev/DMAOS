#!/bin/sh
DMAOS_DIR=$(cd "$(dirname "$0")/.." && pwd)  # this repository
# Benchmark workspace setup. Run before every run of either arm:
#   sh tests/bench_setup.sh
set -e
cd "${BENCH_ROOT:-/workspace/project}"
rm -rf bench && mkdir -p bench/board_src/dashboard bench/verify bench/results
cp $DMAOS_DIR/board_*.py bench/board_src/
cp $DMAOS_DIR/dashboard/*.js $DMAOS_DIR/dashboard/*.html $DMAOS_DIR/dashboard/*.css bench/board_src/dashboard/
cp $DMAOS_DIR/tests/bench_verify/* bench/verify/
echo "verify files: $(ls bench/verify | wc -l) (expected 89)"
for n in 1 2 3 4 5 6 7 8 9 10; do sh bench/verify/T$n.sh >/dev/null 2>&1 && echo "T$n ALREADY PASSES: setup is wrong"; done
echo setup done
