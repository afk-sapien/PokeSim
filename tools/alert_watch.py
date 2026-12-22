"""Turn each new main-page alert of a hosted PokeSim app into a task, so nobody has to spot it.

    ssh HOST "docker exec CONTAINER cat /data/watchdog-problems.json" \\
        | python3 tools/alert_watch.py STATE_JSON [COMMAND...]

The app's watchdog keeps the problems the main page shows (help requests, stalls, repeated trade
failures, errors) in watchdog-problems.json in its data directory. This compares them with the keys
seen on the last run, prints each new one, and runs COMMAND once per new alert with the alert text on
stdin, for example a script that hands it to an agent. An alert that clears and comes back is new
again. Nothing is posted anywhere unless COMMAND does it. Without COMMAND it only prints, and leaves
the state alone, so a run that hands nothing over cannot mark an alert as seen.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

# deploy/systemd/pokesim-alerts.service stops a run after 5 minutes, and its SSH read comes out of that too.
HANDOVER_SECONDS = 45
RUN_SECONDS = 240


def text(problem):
    adventure = f" (adventure {problem['adventure_id']})" if problem.get('adventure_id') else ''
    since = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(problem.get('since') or 0))
    return f"PokeSim alert, {problem['kind']}{adventure}, since {since}: {problem['message']}"


def new_alerts(problems, seen):
    """The problems whose keys were not present on the last run."""
    return [problem for problem in problems if problem['key'] not in seen]


def hand_over(command, message):
    """Whether COMMAND took the alert. One that timed out may have passed it on already, so it can arrive twice."""
    try:
        return subprocess.run(command, input=message, text=True, timeout=HANDOVER_SECONDS).returncode == 0
    except subprocess.TimeoutExpired:
        print(f'The hand-off took over {HANDOVER_SECONDS} seconds and was stopped', file=sys.stderr)
        return False


def load(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []


def save(path, keys):
    """Replace the file in one step, so a run stopped midway leaves one the next run can read."""
    part = path.with_name(path.name + '.part')
    part.write_text(json.dumps(keys), encoding='utf-8')
    part.replace(path)


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    state = Path(argv[1])
    command = argv[2:]
    problems = json.load(sys.stdin)
    seen = set(load(state))
    alerts = new_alerts(problems, seen)
    if not command:
        for problem in alerts:
            print(text(problem))
        return 0
    # The alerts tried and not handed over, the one waiting longest first.
    tried_state = state.with_name(state.stem + '-tried.json')
    tried = load(tried_state)
    # While the app is down its alerts cannot be read, so what is known about them stays.
    if not any(row['kind'] == 'app_down' for row in problems):
        present = {row['key'] for row in problems}
        seen &= present
        tried = [key for key in tried if key in present]
    state.parent.mkdir(parents=True, exist_ok=True)
    save(state, sorted(seen))
    save(tried_state, tried)
    # The ones not tried yet go first, so alerts that keep failing cannot use up every run.
    order = {key: place for place, key in enumerate(tried)}
    alerts.sort(key=lambda problem: order.get(problem['key'], -1))
    failed = False
    deadline = time.monotonic() + RUN_SECONDS
    for problem in alerts:
        key, message = problem['key'], text(problem)
        print(message, flush=True)
        # One that fails, or that there is no time left for, stays unseen, so a later run hands it over.
        if time.monotonic() + HANDOVER_SECONDS > deadline:
            failed = True
            continue
        # Noted before the try, so a run stopped during it counts too.
        tried = [other for other in tried if other != key] + [key]
        save(tried_state, tried)
        if hand_over(command, message):
            seen.add(key)
            save(state, sorted(seen))
        else:
            failed = True
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
