#!/bin/sh
# Runs a whole test suite with as many pytest workers as fit in the memory that is available now, 5 at most.
# Usage: sh tools/test_workers.sh <pytest command>...
# It adds -n <workers> to the command. Start it under the heavy lock of tools/load_gate.sh, so the memory
# of the run before it is free by then.
# A worker of the full suite takes about 1.3G on average, the largest 1.8G, and is given WORKER_MB. RESERVE_MB stays free for the
# desktop, every other program and the replays' own processes.
# The workers must also fit in what is left under the memory limit of every control group the run is in, such
# as pokesim-tests.slice. REPLAYS_MB of that is for the replays when POKESIM_SCENARIO_TESTS is 1.
# POKESIM_TEST_CGROUP names another control group folder, for the tests.
# While fewer than two workers fit it waits. After POKESIM_TEST_MEMORY_WAIT seconds, by default 600, it
# exits with 69 and runs nothing.
MOST=5
WORKER_MB=1300
RESERVE_MB=6144
REPLAYS_MB=3000
[ "${POKESIM_SCENARIO_TESTS:-}" = 1 ] || REPLAYS_MB=0
group=${POKESIM_TEST_CGROUP-/sys/fs/cgroup$(sed -n 's/^0:://p' /proc/self/cgroup 2>/dev/null)}

# The MB left under the tightest limit, or nothing without one. The kernel takes back unused file cache first.
left_in_group() {
  folder=$group
  while [ -n "$folder" ]; do
    if grep -q '^[0-9]' "$folder/memory.max" 2>/dev/null; then
      cat "$folder/memory.max" "$folder/memory.current" "$folder/memory.stat" 2>/dev/null \
        | awk 'NR == 1 {most = $1} NR == 2 {used = $1} $1 == "inactive_file" {used -= $2}
               END {print int((most - used) / 1048576)}'
    fi
    folder=${folder%/*}
  done | sort -n | head -n 1
}

limit=${POKESIM_TEST_MEMORY_WAIT:-600}
waited=0
while :; do
  avail=$(free -m | awk '/^Mem:/ {print $7}')
  left=$(left_in_group)
  room=$((${avail:-0} - RESERVE_MB))
  if [ -n "$left" ] && [ $((left - REPLAYS_MB)) -lt "$room" ]; then
    room=$((left - REPLAYS_MB))
  fi
  fit=$((room / WORKER_MB))
  seen="${avail:-0} MB of memory is available${left:+ and $left MB is left under the run's own limit}"
  [ "$fit" -ge 2 ] && break
  if [ "$waited" -ge "$limit" ]; then
    echo "test workers: $seen after $waited s. Two workers need $((RESERVE_MB + 2 * WORKER_MB)) MB available${left:+ and $((REPLAYS_MB + 2 * WORKER_MB)) MB left}, so no tests run" >&2
    exit 69
  fi
  [ "$waited" -gt 0 ] || echo "test workers: waiting for memory, $seen" >&2
  sleep 10
  waited=$((waited + 10))
done
[ "$fit" -le "$MOST" ] || fit=$MOST
echo "test workers: $fit, $seen" >&2
exec "$@" -n "$fit"
