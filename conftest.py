"""Slow tests on request, Linux host tool tests, and optional sharding for CI.

A test marked `slow` is skipped unless POKESIM_SLOW_TESTS=1. The local nightly run sets it.

A test marked `linux_host` tests a host tool that runs only on Linux. It may carry no skip of its own, so a
missing command like flock fails it on Linux. A test that starts bash, sh or a .sh tool needs the mark or its
own skip on Windows. The installers' POSIX tests skip on Windows only, since install.sh also serves macOS.

POKESIM_TEST_SHARD is "index/total", for example "2/4". Whole test modules go to shards by their run time in
tests/durations.json, which `python tools/record_durations.py` rewrites."""
import json
import os
from pathlib import Path
import sys

import pytest

pytest_plugins = ['tools.run_limits']

DURATIONS = Path(__file__).resolve().parent / 'tests' / 'durations.json'
SLOW_SKIP = pytest.mark.skip(reason='set POKESIM_SLOW_TESTS=1 to run the slow tests, as the local nightly run does')
LINUX_HOST_SKIP = pytest.mark.skip(reason='tests a host tool that runs only on Linux')
LINUX = sys.platform == 'linux'


def recorded():
    """Seconds per test module and per test."""
    try:
        data = json.loads(DURATIONS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}, 1.0
    modules = {name: float(entry['seconds']) for name, entry in data.get('modules', {}).items()}
    per_test = sorted(float(entry['seconds']) / max(1, int(entry['tests'])) for entry in data.get('modules', {}).values())
    return modules, per_test[len(per_test) // 2] if per_test else 1.0


def pytest_collection_modifyitems(config, items):
    hosts = [item for item in items if item.get_closest_marker('linux_host')]
    if LINUX:
        hidden = [item.nodeid for item in hosts if item.get_closest_marker('skip') or item.get_closest_marker('skipif')]
        if hidden:
            raise pytest.UsageError('A Linux host tool test must run on Linux, so it takes no skip of its own: '
                                    + ', '.join(hidden))
    else:
        for item in hosts:
            item.add_marker(LINUX_HOST_SKIP)
    if os.environ.get('POKESIM_SLOW_TESTS') != '1':
        for item in items:
            if item.get_closest_marker('slow'):
                item.add_marker(SLOW_SKIP)
    spec = os.environ.get('POKESIM_TEST_SHARD')
    if not spec:
        return
    index, total = (int(part) for part in spec.split('/'))
    assert 1 <= index <= total, 'POKESIM_TEST_SHARD must look like 2/4'
    modules = {}
    for item in items:
        modules.setdefault(item.nodeid.split('::')[0], []).append(item)
    seconds, per_test = recorded()
    weight = {module: seconds.get(module, per_test * len(tests)) for module, tests in modules.items()}
    loads = [0.0] * total
    owner = {}
    for module in sorted(modules, key=lambda name: (-weight[name], name)):
        lightest = min(range(total), key=lambda shard: (loads[shard], shard))
        owner[module] = lightest + 1
        loads[lightest] += weight[module]
    selected = [item for item in items if owner[item.nodeid.split('::')[0]] == index]
    deselected = [item for item in items if owner[item.nodeid.split('::')[0]] != index]
    assert selected or not items, f'Shard {spec} selected no tests'
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected


SHELLS = {'bash', 'sh'}
started_shells = []


def note_shell(event, args):
    """Keep each shell or .sh tool the running test starts. A command given to the platform's own shell
    (shell=True or os.popen, which is cmd.exe on Windows) counts by the words it runs."""
    if event == 'subprocess.Popen':
        argv = [os.fsdecode(part) for part in args[1]]
        # sys.audit's caller is subprocess's _execute_child, whose `shell` says how the command was given.
        words = ' '.join(argv[2:]).split() if sys._getframe(1).f_locals.get('shell') else [os.fsdecode(args[0]), *argv[1:]]
        if any(Path(word).name in SHELLS or word.endswith('.sh') for word in words):
            started_shells.append(' '.join([Path(words[0]).name, *words[1:2]])[:100])


# Only Linux gives the hook the program and its argument list.
if LINUX:
    sys.addaudithook(note_shell)


@pytest.fixture(autouse=True)
def shells_need_the_linux_host_mark(request):
    started_shells.clear()
    yield
    node = request.node
    # Any skipif passes, whatever its condition, so a skip for another reason hides a missing mark.
    if started_shells and not (node.get_closest_marker('linux_host') or node.get_closest_marker('skipif')):
        pytest.fail(f'starts `{started_shells[0]}`, a host tool Windows lacks, so it needs the linux_host mark '
                    'or a skip of its own that keeps it off Windows', pytrace=False)
