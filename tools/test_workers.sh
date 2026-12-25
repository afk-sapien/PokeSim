#!/bin/sh
# Runs a whole test suite with as many pytest workers as fit in the memory that is available now, 5 at most.
# Usage: sh tools/test_workers.sh <pytest command>...
# It adds -n <workers> to the command. Start it under the heavy lock of tools/load_gate.sh, so the memory
# of the run before it is free by then.
# A worker of the full suite takes about 0.9G and is given WORKER_MB. RESERVE_MB stays free for the
# desktop and every other program. pokesim-tests.slice holds the hard limit for a run that needs more.
# While fewer than two workers fit it waits. After POKESIM_TEST_MEMORY_WAIT seconds, by default 600, it
# exits with 69 and runs nothing.
MOST=5
WORKER_MB=1300
RESERVE_MB=6144
limit=${POKESIM_TEST_MEMORY_WAIT:-600}
waited=0
while :; do
  avail=$(free -m | awk '/^Mem:/ {print $7}')
  fit=$(((${avail:-0} - RESERVE_MB) / WORKER_MB))
  [ "$fit" -ge 2 ] && break
  if [ "$waited" -ge "$limit" ]; then
    echo "test workers: ${avail:-0} MB of memory is available after $waited s and two workers need $((RESERVE_MB + 2 * WORKER_MB)) MB, so no tests run" >&2
    exit 69
  fi
  [ "$waited" -gt 0 ] || echo "test workers: waiting for memory, ${avail:-0} MB is available" >&2
  sleep 10
  waited=$((waited + 10))
done
[ "$fit" -le "$MOST" ] || fit=$MOST
echo "test workers: $fit, with $avail MB of memory available" >&2
exec "$@" -n "$fit"
