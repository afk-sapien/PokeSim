"""Turn the failed tests of a nightly pytest run into problems for alert_watch.py.

    pytest -q -rfE ... | python3 tools/nightly_failures.py REVISION \\
        | python3 tools/alert_watch.py STATE_JSON [COMMAND...]

Each FAILED or ERROR line of pytest's short summary becomes one problem keyed by its test. alert_watch.py
hands over only the keys it did not see on the last run, so a test that fails night after night is
handed over once, on its first failing night, and again only after a night it did not fail.
"""
import json
import re
import sys
import time

SUMMARY = re.compile(r'^(?:FAILED|ERROR) (.+?)(?: - .*)?$')
# Only the lines after this header are the summary. A failure's captured log above it has lines such as
# "ERROR    pokesim.app.registry:registry.py:429 ...", which are not tests.
HEADER = re.compile(r'^=+ short test summary info =+$')


def failures(lines, revision, now):
    night = time.strftime('%Y-%m-%d', time.localtime(now))
    start = next((index + 1 for index, line in enumerate(lines) if HEADER.match(line)), len(lines))
    tests = dict.fromkeys(match[1] for match in map(SUMMARY.match, lines[start:]) if match)
    return [{'key': f'test:{test}', 'kind': 'nightly_test_failed', 'since': now,
             'message': f'{test} fails in the nightly suite at {revision}, first on the night of {night}.'}
            for test in tests]


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    print(json.dumps(failures(sys.stdin.read().splitlines(), argv[1], time.time())))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
