#!/usr/bin/env bash
# Nightly watch: runs Core's real-cartridge tests, runs PokeSim's suite with the
# private saves CI lacks at the commit the local dev instance runs, checks that the hosted
# app is up, and checks that the dev instance's Gen 2 adventures go back to quality hunts
# once training runs out. The hosted app gets the health check alone.
# Each test that fails tonight and did not fail the night before goes to POKESIM_WATCH_ALERT_COMMAND once.
# Writes one log per night and keeps the newest 14.
# Settings come from POKESIM_WATCH_* environment variables. HOST has no default.
# The systemd units in deploy/systemd run it from the watch's own PokeSim clone, which it
# moves to origin/main first. The whole script is one function, so bash has read all of it
# before the clone changes under it.
set -uo pipefail
main() {
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CORE=${POKESIM_WATCH_CORE:-$HOME/.local/share/pokesim-overnight/pokesim-core}
CORE_REPO=${POKESIM_WATCH_CORE_REPO:-https://github.com/afk-sapien/pokesim-core.git}
POKESIM=${POKESIM_WATCH_POKESIM:-$HOME/.local/share/pokesim-overnight/pokesim}
# A worktree of that clone at the commit the dev instance runs, where the private-save tests run.
DEPLOYED=${POKESIM_WATCH_DEPLOYED:-$HOME/.local/share/pokesim-overnight/pokesim-deployed}
POKESIM_REPO=${POKESIM_WATCH_POKESIM_REPO:-https://github.com/afk-sapien/PokeSim.git}
ROMS=${POKESIM_WATCH_ROMS:-$HOME/roms/pokemon}
# Private PokeSim data: stuck scenarios and the other saves CI skips without.
DATA=${POKESIM_WATCH_DATA:-$HOME/Repos/pokesim/data}
# Save states plus a shortcuts.json manifest for Core's shortcut test on real cartridges.
SHORTCUTS=${POKESIM_CORE_SHORTCUT_STATES:-$HOME/roms/pokemon/shortcut-states}
# The SSH host that runs the app. Its health check reads it through docker there, so it needs no login.
HOST=${POKESIM_WATCH_HOST:?set POKESIM_WATCH_HOST to the SSH host running the app}
CONTAINER=${POKESIM_WATCH_CONTAINER:-pokesim-app-pokesim-1}
# The systemd user unit of the dev instance, an app on this machine. Its process names the commit,
# the Python and the data folder, so the tests and the quality hunts follow it after each rebuild.
DEV_UNIT=${POKESIM_WATCH_DEV_UNIT:-pokesim-local-sims}
LOGS=${POKESIM_WATCH_LOGS:-$HOME/.local/state/pokesim-overnight}
# Reads one alert on stdin. Without it a new failing test fails the night as a missed hand-off.
COMMAND=${POKESIM_WATCH_ALERT_COMMAND:-}
KEEP=${POKESIM_WATCH_KEEP:-14}
GATE=${POKESIM_LOAD_GATE:-$HOME/.local/state/pokesim-load}
# One wait covers both test steps. 20 minutes leaves 40 for the memory wait and the tests inside
# the unit's 1 hour start timeout.
GATE_WAIT=${POKESIM_WATCH_GATE_WAIT:-1200}

mkdir -p "$LOGS"
log=$LOGS/$(date +%F).log
exec >>"$log" 2>&1
echo "== $(date -Is) overnight watch"
failed=()
# The steps that ran no tests for lack of network. Each test step syncs its clone once on the network and runs
# offline after, because uv run --locked asks GitHub again for every platform's pyboy-rs wheel once its
# cached copy goes stale.
offline=()
no_memory=''
no_network=''
NO_NETWORK='Could not resolve host|Failed to connect to|Could not connect to server|Network is unreachable|Temporary failure in name resolution|dns error|tcp connect error|failed to lookup address'
online() {
  local out rc
  out=$("$@" 2>&1)
  rc=$?
  [ -z "$out" ] || printf '%s\n' "$out"
  [ "$rc" -eq 0 ] || ! grep -qE "$NO_NETWORK" <<<"$out" || no_network=1
  return "$rc"
}
# Fails step $1 with the reason $2, or names it as not run when the network was missing.
missed() {
  echo "-- $2"
  if [ -n "$no_network" ]; then offline+=("$1"); else failed+=("$1"); fi
  no_network=''
}

[ -d "$POKESIM/.git" ] || git clone -q "$POKESIM_REPO" "$POKESIM"
# Without the network the tests still run at the dev instance's commit when the clone has it.
if ! { online git -C "$POKESIM" fetch -q origin && git -C "$POKESIM" reset -q --hard origin/main \
    && git -C "$POKESIM" clean -qfdx -e .venv; }; then
  if [ -n "$no_network" ]; then
    echo "-- no network, so the PokeSim clone stays at $(git -C "$POKESIM" rev-parse --short HEAD)"
    no_network=''
  else
    echo "-- could not update the PokeSim clone"
    failed+=(pokesim)
  fi
fi
# The dev instance runs `<python> <env>/bin/pokesim app --data-dir <folder> ...` from its code folder,
# with POKESIM_REVISION and GEN2_DATA_DIR in its environment.
dev_python='' dev_data='' dev_code='' dev_revision='' dev_gen2=''
dev_pid=$(systemctl --user show -p MainPID --value "$DEV_UNIT" 2>/dev/null)
# A transient unit is gone from systemd once it stops.
dev_loaded=$(systemctl --user show -p LoadState --value "$DEV_UNIT" 2>/dev/null)
if [ "$dev_loaded" != loaded ]; then
  echo "-- there is no dev instance: $DEV_UNIT is not a unit on this machine"
elif [ "${dev_pid:-0}" -gt 0 ] 2>/dev/null && [ -r "/proc/$dev_pid/environ" ]; then
  mapfile -d '' -t dev_args <"/proc/$dev_pid/cmdline"
  dev_python=${dev_args[0]}
  for i in "${!dev_args[@]}"; do
    case ${dev_args[$i]} in
      --data-dir) dev_data=${dev_args[$((i + 1))]:-} ;;
      --data-dir=*) dev_data=${dev_args[$i]#--data-dir=} ;;
    esac
  done
  dev_code=$(readlink "/proc/$dev_pid/cwd")
  dev_revision=$(tr '\0' '\n' <"/proc/$dev_pid/environ" | sed -n 's/^POKESIM_REVISION=//p')
  dev_gen2=$(tr '\0' '\n' <"/proc/$dev_pid/environ" | sed -n 's/^GEN2_DATA_DIR=//p')
else
  echo "-- the dev instance $DEV_UNIT is not running"
fi
revision=$dev_revision
if ! git -C "$POKESIM" cat-file -e "${revision:-none}^{commit}" 2>/dev/null; then
  echo "-- the dev instance names no known commit (${revision:-none}), so the tests run at origin/main"
  revision=$(git -C "$POKESIM" rev-parse origin/main)
fi

# Both test steps hold the heavy lock and every test slot of tools/load_gate.sh,
# so they never overlap a replay batch or an agent's tests.
mkdir -p "$GATE"
echo "-- waiting up to ${GATE_WAIT}s for the load gate"
exec 9>"$GATE/heavy"
if ! flock -w "$GATE_WAIT" 9; then
  echo "-- load gate stayed busy for ${GATE_WAIT}s"
  failed+=(core pokesim)
else
  slots=()
  for i in 1 2 3 4 5; do
    exec {fd}>"$GATE/slot$i"
    flock "$fd"
    slots+=("$fd")
  done

  [ -d "$CORE/.git" ] || git clone -q "$CORE_REPO" "$CORE"
  if ! { online git -C "$CORE" fetch -q origin && git -C "$CORE" reset -q --hard origin/main \
      && git -C "$CORE" clean -qfdx -e .venv; }; then
    missed core "could not update the Core clone"
  elif ! online uv --directory "$CORE" sync -q --locked --extra dev --extra emulator; then
    missed core "could not sync the Core clone's environment"
  else
    echo "-- core real-ROM tests at $(git -C "$CORE" log -1 --format='%h %s')"
    # Without the states the shortcut test skips quietly, so the watch fails instead.
    if [ ! -f "$SHORTCUTS/shortcuts.json" ]; then
      echo "-- no shortcut states: $SHORTCUTS/shortcuts.json is missing"
      failed+=(core)
    else
      out=$(cd "$CORE" && UV_OFFLINE=1 POKESIM_CORE_ROMS=$ROMS POKESIM_CORE_SHORTCUT_STATES=$SHORTCUTS \
        nice -n 10 uv run -q --locked --extra dev --extra emulator pytest -q -rs -p no:cacheprovider tests/test_real_roms.py 2>&1)
      rc=$?
      echo "$out"
      if [ "$rc" -ne 0 ]; then
        failed+=(core)
      elif grep -q 'POKESIM_CORE_SHORTCUT_STATES to run' <<<"$out"; then
        echo "-- the shortcut test skipped although $SHORTCUTS is set"
        failed+=(core)
      fi
    fi
  fi

  [ -d "$DEPLOYED/.git" ] || [ -f "$DEPLOYED/.git" ] || git -C "$POKESIM" worktree add -q --detach "$DEPLOYED" "$revision"
  if git -C "$DEPLOYED" checkout -q --detach "$revision" && git -C "$DEPLOYED" reset -q --hard \
      && git -C "$DEPLOYED" clean -qfdx -e .venv -e .release-local; then
    echo "-- pokesim private-save tests at the dev instance's $(git -C "$DEPLOYED" log -1 --format='%h %s')"
    # Without the scenarios the private tests skip quietly, so the watch fails instead.
    if [ ! -d "$DATA/scenarios" ]; then
      echo "-- no private scenarios: $DATA/scenarios is missing"
      failed+=(pokesim)
    elif ! online uv --directory "$DEPLOYED" sync -q --locked --extra dev; then
      missed pokesim "could not sync the private-save worktree's environment"
    else
      # /tmp may be held in memory, so the tests' files go to a folder on disk beside the worktree.
      rm -rf "$DEPLOYED-tmp" && mkdir -p "$DEPLOYED-tmp"
      out=$(cd "$DEPLOYED" && export UV_OFFLINE=1 TMPDIR="$DEPLOYED-tmp" \
        && nice -n 10 uv run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data \
        && DATA_DIR=$DATA GEN2_DATA_DIR=$DEPLOYED/.release-local/gen2-data GEN2_CARTRIDGE_DIR=$ROMS \
        ROM_PATH=$ROMS/red.gb BLUE_ROM_PATH=$ROMS/blue.gb YELLOW_ROM_PATH=$ROMS/yellow.gb \
        POKESIM_SCENARIO_TESTS=1 POKESIM_SCENARIOS=$DATA/scenarios \
        nice -n 10 sh "$HERE/test_workers.sh" \
        uv run -q --locked --extra dev pytest -q -rfE --tb=short -p no:cacheprovider --ignore=tests/browser 2>&1)
      rc=$?
      rm -rf "$DEPLOYED-tmp"
      # Everything but the progress dots.
      grep -v -E '^[.sSxXFE]+ *(\[ *[0-9]+%\])?$' <<<"$out"
      case $rc in
        0) ;;
        69) no_memory=1 ;;
        *) failed+=(pokesim) ;;
      esac
      # A run that ended without its counts says nothing about which tests pass, so the record stays.
      if grep -q -E '[0-9]+ (passed|failed|errors?)\b' <<<"$out"; then
        failures=$(python3 "$HERE/nightly_failures.py" "$(git -C "$DEPLOYED" rev-parse --short HEAD)" <<<"$out")
        # A hand-off that fails stays new for the next night and fails this one.
        handover=(sh -c "$COMMAND")
        if [ -z "$COMMAND" ]; then
          echo "-- POKESIM_WATCH_ALERT_COMMAND is not set, so no failing test is handed to anyone"
          handover=(false)
        fi
        python3 "$HERE/alert_watch.py" "$LOGS/nightly-failures.json" "${handover[@]}" <<<"$failures" \
          || failed+=(handover)
      fi
    fi
  else
    echo "-- could not check out $revision for the tests"
    failed+=(pokesim)
  fi
  for fd in "${slots[@]}"; do
    exec {fd}>&-
  done
fi
# The checks below need no machine time, so the gate is free from here.
exec 9>&-

echo "-- app on $HOST"
if ! ssh -o BatchMode=yes -o ConnectTimeout=20 "$HOST" "
  set -e
  docker inspect -f '{{.State.Health.Status}} {{.Config.Image}}' $CONTAINER | tee /dev/stderr | grep -q '^healthy '
  docker exec $CONTAINER pokesim smoke --data-dir /data
"; then
  failed+=(app)
fi

echo "-- Gen 2 quality hunts on the dev instance"
# tools/quality_hunt_watch.py says what it checks. It runs with the dev instance's own Python and never reads
# the site.
if [ "$dev_loaded" != loaded ]; then
  echo "-- no dev instance, so no quality hunt was read"
elif [ -z "$dev_data" ] || [ -z "$dev_code" ]; then
  echo "-- the dev instance $DEV_UNIT names no data folder, so no quality hunt was read"
  failed+=(quality)
elif ! (cd "$dev_code" && env DATA_DIR="$dev_data" ${dev_gen2:+GEN2_DATA_DIR="$dev_gen2"} \
      nice -n 10 "$dev_python" - collect) <"$HERE/quality_hunt_watch.py" \
    | python3 "$HERE/quality_hunt_watch.py" judge "$LOGS/quality-hunts-dev.json"; then
  failed+=(quality)
fi

ls -1t "$LOGS"/*.log | tail -n +$((KEEP + 1)) | xargs -r rm --
[ ${#offline[@]} -eq 0 ] || echo "== no network, tests not run: $(printf '%s\n' "${offline[@]}" | sort -u | paste -sd ' ')"
[ -z "$no_memory" ] || echo "== too little memory, tests not run: pokesim"
if [ ${#failed[@]} -gt 0 ]; then
  echo "== FAILED: ${failed[*]}"
  exit 1
fi
[ ${#offline[@]} -eq 0 ] && [ -z "$no_memory" ] || exit 1
echo "== passed"
}
main "$@"
exit
