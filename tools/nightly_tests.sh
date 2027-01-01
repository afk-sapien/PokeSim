#!/usr/bin/env bash
# Local nightly run: the whole suite on a fresh origin/main, with the private scenario replays and the
# slow tests on. Usage:
#   bash tools/nightly_tests.sh install   write the systemd user units. It enables nothing.
#   bash tools/nightly_tests.sh run       update the nightly clone and run the suite in it
#   bash tools/nightly_tests.sh notify    hand today's verdict line to POKESIM_NIGHTLY_NOTIFY_COMMAND
#   bash tools/nightly_tests.sh soak      update the nightly clone and play the nightly soak in it
#   bash tools/nightly_tests.sh stop WHY  stop a nightly or soak that runs, for work that goes first, and print
#                                         what to start again after it. Its notice says WHY, not a failure.
# The soak (docs/design/nightly-soak.md) adds " | SOAK <what it found>" to the first line of <date>.txt, or
# nothing when clean, and writes <date>-soak.json and the <date>-soak folder with its log and autosaves.
# Each run writes <date>.txt and <date>.log to the results folder. The newest 30 of each kind stay.
# The first line of the .txt file is the verdict, one of:
#   nightly <date> <sha7>: <N> passed, only the known <K> failed
#   nightly <date> <sha7>: <N> passed, none failed
#   nightly <date> <sha7>: NEW FAILURES <test ids>
#   nightly <date> <sha7>: ended by the <stall or time> limit (<why>), <one of the three above for the tests that ran>
#   nightly <date> <sha7>: <N> of <M> tests did not run, since <worker> went down, <one of the first three>
#   nightly <date> <sha7>: no network, tests not run (<the step that needed it>)
#   nightly <date> <sha7>: too little memory, tests not run (<why>), see tools/test_workers.sh
#   nightly <date> <sha7>: a deploy went first, tests not run (<how long it waited>)
# A known failure is a replay that known_replays() in tools/preflight.py names.
# What tools/main_checks.py finds on GitHub adds " | RED MAIN <what it found>" to the verdict. When GitHub cannot
# be read before the tests nor after them, " | checks on main not read" is added, which fails nothing.
# Private settings come from the file POKESIM_NIGHTLY_ENV names, by default operations/nightly.env in
# the data folder of the checkout that runs install:
#   POKESIM_NIGHTLY_ROMS        red.gb, blue.gb, yellow.gb and the Gen II cartridges
#   POKESIM_NIGHTLY_DATA        the private data folder
#   POKESIM_NIGHTLY_SCENARIOS   the stuck scenarios, by default the scenarios folder in the data folder
#   POKESIM_NIGHTLY_NOTIFY_COMMAND  optional, a shell command that reads one verdict line on stdin
#   POKESIM_NIGHTLY_SOAK        optional, the soak's fixtures, by default speed-fixtures in the data folder
# Both services exit nonzero on anything but known failures, and their OnFailure unit runs notify. Without a
# notify command the line stays in the journal.
# Turn the nightly off with systemctl --user disable --now pokesim-nightly.timer, and the soak with
# systemctl --user disable --now pokesim-soak.timer.
# The whole script is one function, so bash has read all of it before the clone changes under it.
set -uo pipefail
main() {
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$HERE")
ENV_FILE=${POKESIM_NIGHTLY_ENV:-${DATA_DIR:-$ROOT/data}/operations/nightly.env}
if [ -f "$ENV_FILE" ]; then
  set -a
  . "$ENV_FILE"
  set +a
fi
CLONE=${POKESIM_NIGHTLY_CLONE:-${XDG_DATA_HOME:-$HOME/.local/share}/pokesim-nightly/pokesim}
REPO=${POKESIM_NIGHTLY_REPO:-https://github.com/afk-sapien/PokeSim.git}
BRANCH=${POKESIM_NIGHTLY_BRANCH:-main}
RESULTS=${POKESIM_NIGHTLY_RESULTS:-${XDG_STATE_HOME:-$HOME/.local/state}/pokesim-nightly}
KEEP=${POKESIM_NIGHTLY_KEEP:-30}
UNITS=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
DAY=${POKESIM_NIGHTLY_DAY:-$(date +%F)}
txt=$RESULTS/$DAY.txt
log=$RESULTS/$DAY.log
soakdir=$RESULTS/$DAY-soak
soaklog=$soakdir/soak.log
# What the stop mode stopped a service for, until its notice went out.
stopped=$RESULTS/.stopped-for
# How long the soak waits for a suite that still runs.
SOAK_WAIT=${POKESIM_NIGHTLY_SOAK_WAIT:-3600}
# How long the suite waits for a deploy, which goes first.
DEPLOY_WAIT=${POKESIM_NIGHTLY_DEPLOY_WAIT:-3600}
# Whether a check on main failed, and what the verdict line says of them.
red=''
on_main=''
# Why the night ran no tests, for a cause outside the code.
not_run=''
no_network=''
# What git and uv print when the machine has no network.
NO_NETWORK='Could not resolve host|Failed to connect to|Could not connect to server|Network is unreachable|Temporary failure in name resolution|dns error|tcp connect error|failed to lookup address'

# Runs a step that needs the network. A failure that names a missing network sets no_network.
online() {
  local out rc
  out=$("$@" 2>&1)
  rc=$?
  [ -z "$out" ] || printf '%s\n' "$out"
  [ "$rc" -eq 0 ] || ! grep -qE "$NO_NETWORK" <<<"$out" || no_network=1
  return "$rc"
}

NOT_READ=' | checks on main not read'
# The arguments go to tools/main_checks.py.
read_main() {
  local found rc
  found=$(uv run -q --locked python tools/main_checks.py "$@")
  rc=$?
  on_main=''
  if [ -n "$found" ]; then
    red=1
    on_main=" | RED MAIN ${found//$'\n'/ }"
  elif [ "$rc" -ne 0 ]; then
    on_main=$NOT_READ
  fi
  [ -z "$on_main" ] || echo "--${on_main# |}"
}

# A run that cannot finish still writes a verdict, so a broken night never looks like a quiet one.
broke() {
  local sha
  sha=$(git -C "$1" rev-parse --short=7 HEAD 2>/dev/null || echo unknown)
  echo "-- $2"
  [ -z "$no_network" ] || not_run='no network'
  if [ -n "$not_run" ]; then
    printf 'nightly %s %s: %s, tests not run (%s)%s\nlog: %s\n' "$DAY" "$sha" "$not_run" "$2" \
      "$on_main" "$log" >"$txt"
  else
    printf 'nightly %s %s: NEW FAILURES (the run broke: %s)%s\nlog: %s\n' "$DAY" "$sha" "$2" \
      "$on_main" "$log" >"$txt"
  fi
  exit 1
}

# The notify command sends only the first line. A second soak on the same day replaces the first's verdict.
soak_verdict() {
  local sha part first
  sha=$(git -C "$ROOT" rev-parse --short=7 HEAD 2>/dev/null || echo unknown)
  part=$(mktemp "$RESULTS/.verdict.XXXXXX")
  if [ -s "$txt" ]; then
    first=$(head -1 "$txt")
    { printf '%s%s\n' "${first%% | SOAK *}" "$1"; tail -n +2 "$txt" | grep -v '^soak: '; } >"$part"
  else
    printf 'nightly %s %s: no suite verdict%s\n' "$DAY" "$sha" "$1" >"$part"
  fi
  printf 'soak: %s at %s, log %s\n' "$RESULTS/$DAY-soak.json" "$sha" "$soaklog" >>"$part"
  mv -f "$part" "$txt"
}

soak_broke() {
  echo "-- $1"
  if [ -n "$no_network" ]; then
    soak_verdict " | SOAK no network, not played ($1)"
  else
    soak_verdict " | SOAK BROKE $1"
  fi
  exit 1
}

# Moves the clone to origin/$BRANCH and syncs its environment. uv run --locked asks GitHub again for every
# platform's pyboy-rs wheel once its cached copy goes stale, so the later calls run offline.
# The arguments are the command that fails the night, which gets the reason last.
move_clone() {
  [ -d "$CLONE/.git" ] || online git clone -q "$REPO" "$CLONE" || "$@" "could not clone $REPO"
  online git -C "$CLONE" fetch -q origin && git -C "$CLONE" reset -q --hard "origin/$BRANCH" \
    && git -C "$CLONE" clean -qfdx -e .venv -e .release-local || "$@" "could not move the clone to origin/$BRANCH"
  online uv --directory "$CLONE" sync -q --locked --extra dev || "$@" "could not sync the clone's environment"
  export UV_OFFLINE=1
}

case ${1:-} in
  install)
    uv=$(command -v uv) || { echo "nightly: uv is not on PATH" >&2; exit 1; }
    # Any slice name reports loaded, so look for the unit file that holds the caps.
    if [ -z "$(systemctl --user show -p FragmentPath --value pokesim-tests.slice 2>/dev/null)" ]; then
      echo "nightly: install the slices first with sh tools/local_sims.sh install" >&2
      exit 1
    fi
    [ -f "$ENV_FILE" ] || echo "nightly: write POKESIM_NIGHTLY_ROMS and POKESIM_NIGHTLY_DATA to $ENV_FILE before the first night" >&2
    [ -d "$CLONE/.git" ] || git clone -q "$REPO" "$CLONE" || exit 1
    mkdir -p "$UNITS"
    cat >"$UNITS/pokesim-nightly.service" <<EOF
[Unit]
Description=PokeSim local nightly tests: the full suite on origin/main with the replays and the slow tests
After=network-online.target
# A new failure, a broken run or a timeout hands today's verdict line on.
OnFailure=pokesim-nightly-failed.service

[Service]
Type=oneshot
Slice=pokesim-tests.slice
# A test worker ended at the slice's memory limit fails the run, which still writes its verdict.
OOMPolicy=continue
Nice=10
Environment="PATH=$(dirname "$uv"):/usr/local/bin:/usr/bin:/bin"
Environment="POKESIM_NIGHTLY_ENV=$ENV_FILE"
Environment="POKESIM_NIGHTLY_CLONE=$CLONE"
Environment="POKESIM_NIGHTLY_RESULTS=$RESULTS"
# The service already runs in the tests slice, so the load gate starts no scope of its own and a stop
# or a timeout ends every test process.
Environment=POKESIM_LOAD_GATE_SLICE=
ExecStart=/bin/bash "$CLONE/tools/nightly_tests.sh" run
TimeoutStartSec=4h
EOF
    cat >"$UNITS/pokesim-nightly-failed.service" <<EOF
[Unit]
Description=Hand a failed PokeSim nightly verdict to POKESIM_NIGHTLY_NOTIFY_COMMAND

[Service]
Type=oneshot
Environment="PATH=$(dirname "$uv"):/usr/local/bin:/usr/bin:/bin"
Environment="POKESIM_NIGHTLY_ENV=$ENV_FILE"
Environment="POKESIM_NIGHTLY_RESULTS=$RESULTS"
ExecStart=/bin/bash "$CLONE/tools/nightly_tests.sh" notify
TimeoutStartSec=5min
EOF
    cat >"$UNITS/pokesim-nightly.timer" <<EOF
[Unit]
Description=Run the PokeSim local nightly tests at 02:00

[Timer]
OnCalendar=*-*-* 02:00:00
# A night the machine was off is skipped, so a late start never lands on the day's work.
Persistent=false

[Install]
WantedBy=timers.target
EOF
    cat >"$UNITS/pokesim-soak.service" <<EOF
[Unit]
Description=PokeSim nightly soak: the deep postgame fixtures on origin/main for about 90 minutes
After=network-online.target
# A failed or broken soak hands today's verdict line on.
OnFailure=pokesim-nightly-failed.service

[Service]
Type=oneshot
Slice=pokesim-tests.slice
# A child ended at the slice's memory limit fails the soak, which still writes its verdict.
OOMPolicy=continue
Nice=10
Environment="PATH=$(dirname "$uv"):/usr/local/bin:/usr/bin:/bin"
Environment="POKESIM_NIGHTLY_ENV=$ENV_FILE"
Environment="POKESIM_NIGHTLY_CLONE=$CLONE"
Environment="POKESIM_NIGHTLY_RESULTS=$RESULTS"
ExecStart=/bin/bash "$CLONE/tools/nightly_tests.sh" soak
# An hour for a suite that still runs, an hour for the heavy lock, the 2 hour wall and the reports.
TimeoutStartSec=4h30min
# A stop gives each child 120 seconds to write its report, and the soak then writes its verdict.
TimeoutStopSec=5min
EOF
    cat >"$UNITS/pokesim-soak.timer" <<EOF
[Unit]
Description=Run the PokeSim nightly soak at 04:00, after the overnight watch

[Timer]
OnCalendar=*-*-* 04:00:00
Persistent=false

[Install]
WantedBy=timers.target
EOF
    echo "nightly: wrote pokesim-nightly.service, pokesim-nightly-failed.service, pokesim-nightly.timer,"
    echo "nightly: pokesim-soak.service and pokesim-soak.timer to $UNITS"
    echo "nightly: enable it with systemctl --user daemon-reload && systemctl --user enable --now pokesim-nightly.timer"
    echo "nightly: and the soak with systemctl --user enable --now pokesim-soak.timer"
    echo "nightly: turn them off with systemctl --user disable --now pokesim-nightly.timer pokesim-soak.timer"
    echo "nightly: each run writes $RESULTS/<date>.txt"
    [ -n "${POKESIM_NIGHTLY_NOTIFY_COMMAND:-}" ] \
      || echo "nightly: no POKESIM_NIGHTLY_NOTIFY_COMMAND in $ENV_FILE, so a failed night shows only in the journal" >&2
    ;;
  stop)
    [ -n "${2:-}" ] || { echo "nightly: say what it is stopped for" >&2; exit 2; }
    mkdir -p "$RESULTS"
    for unit in pokesim-nightly.service pokesim-soak.service; do
      case $(systemctl --user show -p ActiveState --value "$unit") in
        active|activating)
          printf '%s\n' "$2" >"$stopped"
          systemctl --user stop "$unit"
          echo "nightly: stopped $unit. Start it again with systemctl --user start --no-block $unit"
          ;;
      esac
    done
    ;;
  notify)
    # A note older than a stop takes is left over, and hides no failure.
    if [ -n "$(find "$stopped" -mmin -10 2>/dev/null)" ]; then
      line="nightly $DAY: stopped for $(head -1 "$stopped"), it starts again after that"
      rm -f "$stopped"
    elif [ -f "$txt" ]; then
      line=$(head -1 "$txt")
    else
      line="nightly $DAY: NEW FAILURES (the run broke before it wrote a verdict, see journalctl --user -u pokesim-nightly -u pokesim-soak)"
    fi
    if [ -z "${POKESIM_NIGHTLY_NOTIFY_COMMAND:-}" ]; then
      echo "nightly: $line"
      echo "nightly: no POKESIM_NIGHTLY_NOTIFY_COMMAND in $ENV_FILE, so this line stays in the journal"
      exit 0
    fi
    printf '%s\n' "$line" | sh -c "$POKESIM_NIGHTLY_NOTIFY_COMMAND"
    ;;
  run)
    mkdir -p "$RESULTS"
    # The suite step inherits the lock.
    exec 8>"$RESULTS/.lock"
    flock -n 8 || { echo "nightly: another run is under way" >&2; exit 1; }
    exec >"$log" 2>&1
    echo "== $(date -Is) nightly tests on origin/$BRANCH"
    move_clone broke "$CLONE"
    [ -f "$CLONE/tools/nightly_tests.sh" ] || broke "$CLONE" "origin/$BRANCH has no tools/nightly_tests.sh"
    export POKESIM_NIGHTLY_ENV=$ENV_FILE POKESIM_NIGHTLY_RESULTS=$RESULTS POKESIM_NIGHTLY_DAY=$DAY
    exec bash "$CLONE/tools/nightly_tests.sh" suite
    ;;
  suite)
    mkdir -p "$RESULTS"
    exec >>"$log" 2>&1
    cd "$ROOT" || broke "$ROOT" "could not enter $ROOT"
    sha=$(git rev-parse --short=7 HEAD)
    echo "-- suite at $(git log -1 --format='%h %s')"
    # Read before the tests, so the day it looks back over ends near the timer's start each night.
    read_main
    ROMS=${POKESIM_NIGHTLY_ROMS:-}
    DATA=${POKESIM_NIGHTLY_DATA:-}
    SCENARIOS=${POKESIM_NIGHTLY_SCENARIOS:-${DATA:+$DATA/scenarios}}
    # Without these the private tests skip quietly, so the run refuses instead.
    [ -n "$ROMS" ] && [ -f "$ROMS/red.gb" ] || broke "$ROOT" "no ROM folder: set POKESIM_NIGHTLY_ROMS in $ENV_FILE"
    [ -n "$DATA" ] && [ -d "$DATA" ] || broke "$ROOT" "no data folder: set POKESIM_NIGHTLY_DATA in $ENV_FILE"
    [ -n "$SCENARIOS" ] && [ -d "$SCENARIOS" ] || broke "$ROOT" "no scenarios folder at ${SCENARIOS:-(unset)}"
    uv run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data \
      || broke "$ROOT" "could not prepare the Gen II data"
    export DATA_DIR=$DATA GEN2_DATA_DIR=$ROOT/.release-local/gen2-data GEN2_CARTRIDGE_DIR=$ROMS \
      ROM_PATH=$ROMS/red.gb BLUE_ROM_PATH=$ROMS/blue.gb YELLOW_ROM_PATH=$ROMS/yellow.gb \
      POKESIM_SCENARIO_TESTS=1 POKESIM_SCENARIOS=$SCENARIOS POKESIM_SLOW_TESTS=1
    out=$(mktemp)
    # /tmp may be held in memory, so the tests' files go to a folder on disk beside the clone.
    rm -rf "$ROOT-tmp" && mkdir -p "$ROOT-tmp"
    deploy_end=$((SECONDS + DEPLOY_WAIT))
    rc=76
    # 76 says that a deploy began while the suite waited for the heavy lock, so it lets go and waits again.
    while [ "$rc" -eq 76 ]; do
      if ! sh tools/load_gate.sh after-deploy $((deploy_end - SECONDS)); then
        rm -rf "$ROOT-tmp" "$out"
        not_run='a deploy went first' && broke "$ROOT" "one still ran after $DEPLOY_WAIT seconds"
      fi
      # The outer limit covers the waits for the heavy lock and for memory, and the inner one the tests alone.
      TMPDIR=$ROOT-tmp timeout 3h sh tools/load_gate.sh heavy \
        sh -c 'sh tools/load_gate.sh after-deploy 0 || exit 76; exec "$@"' sh sh tools/test_workers.sh timeout 2h \
        uv run -q --locked --extra dev pytest -q -rfEs -p no:cacheprovider --ignore=tests/browser 2>&1 | tee "$out"
      rc=${PIPESTATUS[0]}
    done
    rm -rf "$ROOT-tmp"
    summary=$(grep -E '^(=+ )?[0-9]+ (passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?)\b.* in [0-9.]+s' "$out" | tail -1)
    # xdist names a test in an xdist_group with an @<group> suffix, which the ids drop.
    mapfile -t bad < <(awk '/short test summary info/ {s = 1; next} s && /^(FAILED|ERROR) [^ ]/' "$out" \
      | sed -E 's/^(FAILED|ERROR) //; s/ - .*$//; s/@[^][ @]*$//' | sort -u)
    # tools/run_limits.py says why it ended a run, which pytest reports as an interrupt.
    ended=$(sed -nE 's/^run limits: (.*), so the run ends here\..*/\1/p' "$out" | head -1)
    missing=$(sed -nE 's/^run limits: ([0-9]+ of [0-9]+ tests did not run, .*)/\1/p' "$out" | tail -1)
    rm -f "$out"
    case $rc in
      0 | 1) ended='' ;;
      69) not_run='too little memory' && broke "$ROOT" "two test workers did not fit, see the log" ;;
      124) broke "$ROOT" "the run passed its time limit" ;;
      *) [ -n "$ended" ] || broke "$ROOT" "pytest exited with $rc" ;;
    esac
    case $ended in
      '') ;;
      'no test'*) ended="ended by the stall limit ($ended)" ;;
      *) ended="ended by the time limit ($ended)" ;;
    esac
    [ -z "$missing" ] || ended="${ended:+$ended, }$missing"
    [ -n "$summary" ] || broke "$ROOT" "${ended:+$ended, }pytest printed no summary"
    [ "$rc" -eq 0 ] || [ -n "$ended" ] || [ ${#bad[@]} -gt 0 ] || broke "$ROOT" "pytest failed but named no test"
    [ -f "$SCENARIOS/known-failures.txt" ] \
      || echo "-- no known-failures.txt in the scenarios folder, so only the index rows that expect stuck are known"
    list=$(uv run -q --locked python -c 'from tools import preflight
print(*sorted(preflight.known_replays()), sep="\n")') || broke "$ROOT" "could not read the known failures"
    known=()
    [ -z "$list" ] || mapfile -t known <<<"$list"
    replay='tests/test_scenarios.py::test_the_player_gets_going_again['
    new=() seen=()
    for id in "${bad[@]}"; do
      name=''
      case $id in "$replay"*']') name=${id#"$replay"} && name=${name%]} ;; esac
      if [ -n "$name" ] && printf '%s\n' "${known[@]}" | grep -qxF -- "$name"; then
        seen+=("$name")
      else
        new+=("$id")
      fi
    done
    quiet=()
    for name in "${known[@]}"; do
      printf '%s\n' "${seen[@]}" | grep -qxF -- "$name" || quiet+=("$name")
    done
    passed=$(grep -oE '[0-9]+ passed' <<<"$summary" | grep -oE '[0-9]+' || echo 0)
    if [ ${#new[@]} -gt 0 ]; then
      verdict="NEW FAILURES ${new[*]}"
    elif [ ${#seen[@]} -gt 0 ]; then
      verdict="$passed passed, only the known ${#seen[@]} failed"
    else
      verdict="$passed passed, none failed"
    fi
    # A run that ended early cannot say which known failures passed.
    [ -z "$ended" ] || { verdict="$ended, $verdict" && quiet=(); }
    # Two hours more than before the tests, so the same day is looked back over.
    [ "$on_main" != "$NOT_READ" ] || read_main --wait --hours 26
    verdict=$verdict$on_main
    {
      echo "nightly $DAY $sha: $verdict"
      [ ${#quiet[@]} -eq 0 ] || echo "known failures that did not fail: ${quiet[*]}"
      echo "log: $log"
      echo "$summary"
      [ ${#bad[@]} -eq 0 ] || printf 'failed: %s\n' "${bad[@]}"
    } >"$txt"
    cat "$txt"
    for kind in txt log; do
      ls -1t "$RESULTS"/[0-9]*."$kind" 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm --
    done
    [ ${#new[@]} -eq 0 ] && [ -z "$red" ] && [ -z "$ended" ]
    ;;
  soak)
    mkdir -p "$soakdir"
    exec 8>"$RESULTS/.lock"
    exec >"$soaklog" 2>&1
    echo "== $(date -Is) nightly soak on origin/$BRANCH"
    trap 'soak_broke "stopped from outside before the soak began"' TERM INT
    # The suite holds this lock until it has written its verdict, and the clone must not move under it.
    flock -w "$SOAK_WAIT" 8 || soak_broke "the suite still held the nightly lock after $SOAK_WAIT seconds"
    move_clone soak_broke
    [ -f "$CLONE/tools/nightly_soak.py" ] || soak_broke "origin/$BRANCH has no tools/nightly_soak.py"
    export POKESIM_NIGHTLY_ENV=$ENV_FILE POKESIM_NIGHTLY_RESULTS=$RESULTS POKESIM_NIGHTLY_DAY=$DAY
    exec bash "$CLONE/tools/nightly_tests.sh" soak-play
    ;;
  soak-play)
    mkdir -p "$soakdir"
    exec >>"$soaklog" 2>&1
    cd "$ROOT" || soak_broke "could not enter $ROOT"
    echo "-- soak at $(git log -1 --format='%h %s' 2>/dev/null)"
    DATA=${POKESIM_NIGHTLY_DATA:-}
    FIXTURES=${POKESIM_NIGHTLY_SOAK:-${DATA:+$DATA/speed-fixtures}}
    [ -n "$FIXTURES" ] && [ -d "$FIXTURES" ] \
      || soak_broke "no fixtures folder at ${FIXTURES:-(unset)}: set POKESIM_NIGHTLY_SOAK or POKESIM_NIGHTLY_DATA in $ENV_FILE"
    uv run -q --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data \
      || soak_broke "could not prepare the Gen II data"
    export GEN2_DATA_DIR=$ROOT/.release-local/gen2-data
    # A stop from outside reaches every process of the service. The soak still prints its verdict then, so
    # this step must outlive it.
    trap 'echo "-- stopped from outside"' TERM INT
    out=$(mktemp "$RESULTS/.soak.XXXXXX")
    uv run -q --locked python tools/nightly_soak.py run --fixtures "$FIXTURES" --results "$RESULTS" --day "$DAY" >"$out"
    rc=$?
    suffix=$(tail -1 "$out")
    rm -f "$out"
    case $rc in
      0) ;;
      1) [ -n "$suffix" ] || suffix=' | SOAK BROKE the soak failed but printed no verdict' ;;
      *) suffix=" | SOAK BROKE nightly_soak.py exited with $rc" ;;
    esac
    soak_verdict "$suffix"
    head -1 "$txt"
    ls -1t "$RESULTS"/[0-9]*-soak.json 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f --
    ls -1dt "$RESULTS"/[0-9]*-soak/ 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -rf --
    [ "$rc" -eq 0 ]
    ;;
  *)
    echo "usage: bash tools/nightly_tests.sh install | run | notify | soak | stop WHY" >&2
    exit 2
    ;;
esac
}
main "$@"
exit
