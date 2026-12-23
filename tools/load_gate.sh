#!/bin/sh
# Shared load gate for local agents and the nightly watch on one machine.
# Usage: sh load_gate.sh pytest <command...>   one of five test slots (run pytest at -n 2)
#        sh load_gate.sh heavy <command...>    replay batch, full suite or docker build, alone
# Five slots at -n 2 fill 10 processes. A heavy run, itself at most 6 worker processes (pytest -n 6,
# or the ladder gate's six rungs), takes the heavy lock and then all five slots, so no test runs beside it.
# The lock files live in POKESIM_LOAD_GATE, by default ~/.local/state/pokesim-load.
# A heavy run exports POKESIM_LOAD_GATE_HEAVY=1, and a load gate inside it runs its command at once,
# since waiting on a lock its own parent holds would never end.
# Every gated command runs at nice 10 or lower priority, so callers need not remember to add it.
# Where the PokeSim slices are installed (sh tools/local_sims.sh install), every gated command runs as a
# systemd scope in POKESIM_LOAD_GATE_SLICE, by default pokesim-tests.slice, so test runs and the sims
# together stay inside the 12 core cap and test runs stay under 10G. An empty value runs without a scope.
# When the command ends, for any reason, the gate stops its scope, so nothing the command started outlives
# it, not even a process that left its session. The scope is $POKESIM_LOAD_GATE_SCOPE-<gate pid>.scope,
# pokesim-gate-<pid>.scope by default. To end a gated run from outside, such as a memory guard, stop its
# scope (systemctl --user stop 'PREFIX-*.scope'). A signal to a process group misses a command under
# timeout, which starts a group of its own, and a signal to the gate alone waits for the command to end.
# Without the slices (CI, or no user manager) there is no scope, and nothing stops what outlives the command.
# A job started under a memory cap of its own (systemd-run -p MemoryMax=...) starts once that much memory is
# available. POKESIM_LOAD_GATE_MEMORY names another figure in MB, and an empty value never waits. The job waits
# while it holds its lock or slot, so the memory of the run before it is free by then. After
# POKESIM_LOAD_GATE_MEMORY_WAIT seconds, by default 1800, the gate exits with 69 and the command never runs.
available() {
  free -m 2>/dev/null | awk '/^Mem:/ {print $7}'
}
# The gate's own call, made under the lock: load_gate.sh memory <cap in MB> <command...>
if [ "$1" = memory ]; then
  cap=$2
  shift 2
  limit=${POKESIM_LOAD_GATE_MEMORY_WAIT:-1800}
  waited=0
  while avail=$(available) && [ -n "$avail" ] && [ "$avail" -lt "$cap" ]; do
    if [ "$waited" -ge "$limit" ]; then
      echo "load gate: gave up after $limit s, $avail MB of memory is available and the job's cap is $cap MB. The command did not run" >&2
      exit 69
    fi
    [ "$waited" -gt 0 ] || echo "load gate: waiting for memory, $avail MB is available and the job's cap is $cap MB. Gives up after $limit s" >&2
    sleep 10
    waited=$((waited + 10))
  done
  exec "$@"
fi
n=$(ps -o nice= -p $$ | tr -d ' ')
if [ "${n:-0}" -lt 10 ]; then
  exec nice -n $((10 - ${n:-0})) sh "$0" "$@"
fi
D=${POKESIM_LOAD_GATE:-$HOME/.local/state/pokesim-load}
mkdir -p "$D"
mode=$1
shift
if [ "$POKESIM_LOAD_GATE_HEAVY" = 1 ] && { [ "$mode" = pytest ] || [ "$mode" = heavy ]; }; then
  exec "$@"
fi
# /dev/shm is RAM, so scratch left there shows up only as low memory. Name it when memory is low.
avail=$(available)
if [ -n "$avail" ] && [ "$avail" -lt 4096 ]; then
  shm=$(df -m /dev/shm 2>/dev/null | awk 'NR == 2 {print $3}')
  echo "load gate: only $avail MB of memory is available, and /dev/shm (RAM) holds ${shm:-no} MB. Remove finished scratch, see AGENTS.md" >&2
fi
SLICE=${POKESIM_LOAD_GATE_SLICE-pokesim-tests.slice}
if [ -n "$SLICE" ] && { [ "$mode" = pytest ] || [ "$mode" = heavy ]; } && command -v systemd-run >/dev/null 2>&1; then
  # systemd makes up any slice it is asked about and calls it loaded, so only a unit file proves the
  # caps exist. No user manager (a CI container) runs the command without a scope or a warning.
  if unit=$(systemctl --user show -p FragmentPath --value "$SLICE" 2>/dev/null); then
    if [ -n "$unit" ]; then
      scope=${POKESIM_LOAD_GATE_SCOPE:-pokesim-gate}-$$.scope
      # A trapped signal ends the gate through exit, so the stop runs on every way out but SIGKILL.
      trap 'systemctl --user stop "$scope" >/dev/null 2>&1' EXIT
      trap 'exit 129' HUP
      trap 'exit 130' INT
      trap 'exit 143' TERM
      # A process that ignores SIGTERM gets SIGKILL 10 s into the stop instead of systemd's 90.
      set -- systemd-run --user --scope --quiet --collect --slice="$SLICE" --unit="$scope" \
        --property=TimeoutStopSec=10s "$@"
    else
      echo "load gate: $SLICE is not installed, so this run is not capped. Install it with sh tools/local_sims.sh install" >&2
    fi
  fi
fi
# Read here, outside the scope, which is not the cgroup that holds the job's cap.
cap=${POKESIM_LOAD_GATE_MEMORY-$(awk '/^[0-9]+$/ {print int($1 / 1048576)}' \
  "/sys/fs/cgroup$(sed -n 's/^0:://p' /proc/self/cgroup 2>/dev/null)/memory.max" 2>/dev/null)}
if [ -n "$cap" ]; then
  set -- sh "$0" memory "$cap" "$@"
fi
case $mode in
  pytest)
    while :; do
      for i in 1 2 3 4 5; do
        flock -n -E 75 "$D/slot$i" "$@"
        rc=$?
        [ "$rc" -ne 75 ] && exit "$rc"
      done
      sleep 5
    done
    ;;
  heavy)
    flock -n "$D/heavy" true || echo "load gate: waiting for the heavy lock in $D" >&2
    POKESIM_LOAD_GATE_HEAVY=1
    export POKESIM_LOAD_GATE_HEAVY
    # No exec, so the gate is still here to stop the scope when the command ends.
    flock "$D/heavy" flock "$D/slot1" flock "$D/slot2" flock "$D/slot3" flock "$D/slot4" flock "$D/slot5" "$@"
    exit
    ;;
  *)
    echo "usage: sh load_gate.sh pytest|heavy <command...>" >&2
    exit 2
    ;;
esac
