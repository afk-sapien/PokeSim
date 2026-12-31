#!/bin/sh
# Shared load gate for local agents and the nightly watch on one machine.
# Usage: sh load_gate.sh pytest <command...>   one of five test slots (run pytest at -n 2)
#        sh load_gate.sh heavy <command...>    replay batch, full suite or docker build, alone
#        sh load_gate.sh after-deploy <s>      wait up to <s> seconds while a deploy is under way, else exit with 1
# A deploy holds the lock file "deploy" from its first step to its last (flock -o <folder>/deploy <command...>), and
# the lock goes with that process however it ends. Only the runs of the night ask for it, before the heavy lock.
# A heavy run, at most 6 worker processes, takes the heavy lock and all five slots.
# The lock files live in POKESIM_LOAD_GATE, by default ~/.local/state/pokesim-load.
# A heavy run exports POKESIM_LOAD_GATE_HEAVY=1, and a load gate inside it runs its command at once,
# since waiting on a lock its own parent holds would never end.
# Where the PokeSim slices are installed (sh tools/local_sims.sh install), every gated command runs as a
# systemd scope in POKESIM_LOAD_GATE_SLICE, by default pokesim-tests.slice. An empty value runs without one.
# The gate stops the scope when the command ends, so nothing the command started outlives it. The scope is
# $POKESIM_LOAD_GATE_SCOPE-<gate pid>.scope, pokesim-gate-<pid>.scope by default. To end a gated run from
# outside, stop its scope (systemctl --user stop 'PREFIX-*.scope'). A signal to a process group misses a
# command under timeout, which starts a group of its own, and one to the gate waits for the command to end.
# A job under a memory cap of its own (systemd-run -p MemoryMax=...) starts once that much memory is
# available. POKESIM_LOAD_GATE_MEMORY names another figure in MB, and an empty value never waits. After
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
if [ "$mode" = after-deploy ]; then
  flock -n -s "$D/deploy" true && exit 0
  [ "$1" -gt 0 ] || exit 1
  exec flock -w "$1" -s "$D/deploy" true
fi
if [ "$POKESIM_LOAD_GATE_HEAVY" = 1 ] && { [ "$mode" = pytest ] || [ "$mode" = heavy ]; }; then
  exec "$@"
fi
# /dev/shm is RAM, so scratch left there shows up only as low memory.
avail=$(available)
if [ -n "$avail" ] && [ "$avail" -lt 4096 ]; then
  shm=$(df -m /dev/shm 2>/dev/null | awk 'NR == 2 {print $3}')
  echo "load gate: only $avail MB of memory is available, and /dev/shm (RAM) holds ${shm:-no} MB. Remove finished scratch, see AGENTS.md" >&2
fi
SLICE=${POKESIM_LOAD_GATE_SLICE-pokesim-tests.slice}
if [ -n "$SLICE" ] && { [ "$mode" = pytest ] || [ "$mode" = heavy ]; } && command -v systemd-run >/dev/null 2>&1; then
  # systemd calls any slice name loaded, so only a unit file proves the caps exist.
  if unit=$(systemctl --user show -p FragmentPath --value "$SLICE" 2>/dev/null); then
    if [ -n "$unit" ]; then
      scope=${POKESIM_LOAD_GATE_SCOPE:-pokesim-gate}-$$.scope
      # A trapped signal ends the gate through exit, so the stop runs on every way out but SIGKILL.
      trap 'systemctl --user stop "$scope" >/dev/null 2>&1' EXIT
      trap 'exit 129' HUP
      trap 'exit 130' INT
      trap 'exit 143' TERM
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
