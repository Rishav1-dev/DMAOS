#!/bin/sh
# Benchmark workspace setup. Run before every run of either arm:
#   sh /workspace/oportunity-finder/DMAOS-staging/DMAOS/tests/bench_setup.sh
set -e
cd /workspace/oportunity-finder
rm -rf bench && mkdir -p bench/board_src/dashboard bench/verify bench/results
cp DMAOS-staging/DMAOS/board_*.py bench/board_src/
cp DMAOS-staging/DMAOS/dashboard/*.js DMAOS-staging/DMAOS/dashboard/*.html DMAOS-staging/DMAOS/dashboard/*.css bench/board_src/dashboard/
cp DMAOS-staging/DMAOS/tests/bench_verify/* bench/verify/
echo "verify files: $(ls bench/verify | wc -l) (expected 20)"
for n in 1 2 3 4 5 6 7 8 9 10; do sh bench/verify/T$n.sh >/dev/null 2>&1 && echo "T$n ALREADY PASSES: setup is wrong"; done
echo setup done
