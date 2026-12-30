import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
from types import SimpleNamespace

import pytest

# Windows lacks fcntl but still collects this module.
pytest.importorskip('fcntl', reason='the soak tools are Linux host tools')
from test_store_busy import wal_only_rows  # noqa: E402

from pokesim.app.coordinator import SUMMARY  # noqa: E402
from tools import image_trial, live_soak  # noqa: E402

pytestmark = pytest.mark.linux_host

LINE ='2026-11-11 10:05:00,000 {level} pokesim.app.{name}: {message}'


def trial_log(*extra, passes=30, gen1=3, gen2=3, failed=0, rest1=0, rest2=0, summary=True):
    lines = [LINE.format(level='INFO', name='manager', message='Started 6 adventures')]
    if summary:
        lines.append(LINE.format(level='INFO', name='coordinator', message=SUMMARY % (5, passes, failed, gen1, gen2, rest1, rest2)))
    return '\n'.join([*lines, *extra]) + '\n'


def trial_probes(wanted=6, running=6, health=0, restarts=0):
    """A probe a minute. The boot's probes see nothing running yet."""
    return [{'seconds': seconds, 'restarts': restarts, 'wanted': wanted, 'health': 1 if booting else health,
             'running': 0 if booting else running}
            for seconds in range(60, image_trial.MIN_SECONDS + 1, 60)
            for booting in [seconds < image_trial.BOOT_SECONDS]]


def test_the_summary_pattern_reads_the_coordinators_line():
    totals = image_trial.summaries(SUMMARY % (5, 30, 1, 12, 9, 6, 0) + '\n' + SUMMARY % (5, 29, 0, 3, 4, 1, 2))
    assert totals == {'lines': 2, 'passes': 59, 'failed': 1, 'gen1': 15, 'gen2': 13, 'gen1_rest': 7, 'gen2_rest': 2}


@pytest.mark.parametrize('first, last, problems', [
    # Red and Yellow traded in minute 1 and rested, so 2 of 19 passes rated their offers.
    ({'gen1': 2, 'gen2': 19, 'rest1': 17}, {}, []),
    # The rest is over after the first summary, and the one the stop writes covers it.
    ({'gen1': 2, 'gen2': 19}, {'gen1': 9, 'gen2': 9}, []),
    # A pause after a failed try is no rest.
    ({'gen1': 2, 'gen2': 19}, {'gen1': 0, 'gen2': 9},
     ['2 passes rated Red, Blue or Yellow offers and 0 found a rest after a trade, under 3']),
    ({'gen1': 0, 'gen2': 0}, {'gen1': 0, 'gen2': 0},
     [f'0 passes rated {games} offers and 0 found a rest after a trade, under 3'
      for games in ('Red, Blue or Yellow', 'Gold, Silver or Crystal')])])
def test_a_trial_counts_every_pass_until_the_stop_and_a_rest_after_a_trade(first, last, problems):
    log = trial_log(passes=19, **first)
    ended = log + trial_log(LINE.format(level='ERROR', name='loops', message='PokeSim is shutting down'), **last) if last else ''
    assert image_trial.judge(trial_probes(), log, 6, image_trial.MIN_SECONDS, ended)[0] == problems


def test_a_clean_trial_passes_even_while_the_boot_starts_nothing():
    problems, found = image_trial.judge(trial_probes(), trial_log(), 6, image_trial.MIN_SECONDS)
    assert problems == []
    assert found['trades']['passes'] == 30


@pytest.mark.parametrize(('probes', 'log', 'seconds', 'problem'), [
    (trial_probes(), trial_log(), image_trial.MIN_SECONDS - 60, 'ran 9 minutes, under 10'),
    (trial_probes(), trial_log(LINE.format(level='ERROR', name='loops', message='cable-coordinator failed')),
     image_trial.MIN_SECONDS, '1 error lines'),
    (trial_probes(), trial_log('Traceback (most recent call last):'), image_trial.MIN_SECONDS, '1 error lines'),
    (trial_probes(), trial_log(LINE.format(
        level='WARNING', name='supervisor', message='Adventure 1a2b restarts in 30 seconds because it exited, '
        'restart 1 in a row')), image_trial.MIN_SECONDS, '1 adventure restart or unhealthy lines'),
    (trial_probes(), trial_log(failed=1), image_trial.MIN_SECONDS, '1 trade scheduler passes failed'),
    (trial_probes(), trial_log(gen2=2), image_trial.MIN_SECONDS,
     '2 passes rated Gold, Silver or Crystal offers and 0 found a rest after a trade, under 3'),
    (trial_probes(), trial_log(summary=False), image_trial.MIN_SECONDS, 'no trade summary line'),
    (trial_probes(running=5), trial_log(), image_trial.MIN_SECONDS, '6 probes saw under 6 adventures running, lowest 5'),
    (trial_probes(health=1), trial_log(), image_trial.MIN_SECONDS, 'the health check failed at 6 probes'),
    (trial_probes(restarts=1), trial_log(), image_trial.MIN_SECONDS, 'the container restarted 1 times'),
    (trial_probes()[:3] + [{'seconds': 600, 'error': 'the container is gone'}], trial_log(), image_trial.MIN_SECONDS,
     '1 probes failed, first: the container is gone'),
])
def test_each_bar_fails_the_trial(probes, log, seconds, problem):
    problems, _ = image_trial.judge(probes, log, 6, seconds)
    assert problem in problems


def test_the_copy_takes_only_the_app_folder_and_compose_file_and_no_secret(tmp_path):
    database = tmp_path / 'app.sqlite'
    db = sqlite3.connect(database)
    db.execute('CREATE TABLE adventures (id TEXT, archived INTEGER, desired_state TEXT, state TEXT)')
    db.executemany('INSERT INTO adventures VALUES (?, ?, ?, ?)', [
        ('a', 0, 'running', 'stopped'), ('b', 0, 'running', 'stopped'), ('c', 0, 'stopped', 'stopped'),
        ('d', 1, 'running', 'stopped')])
    db.commit()
    db.close()
    backup = tmp_path / 'cold.tar.gz'
    files = {'./app/app.sqlite': database.read_bytes(), './app/manager.json': b'{"url": "https://app.example"}',
             './app/adventures/a/save.state': b'save', './compose.yaml': b'services: {}\n'}
    secrets = {f'./app/{name}': b'secret' for name in image_trial.SECRETS}
    outside = {'./.env': b'AUTH=accounts\n', './admin-initial-password.txt': b'secret',
               './app.failed-1/app.sqlite': b'old', './backups/pre.tar.gz': b'old'}
    with tarfile.open(backup, 'w:gz') as archive:
        for name, body in {**files, **secrets, **outside}.items():
            member = tarfile.TarInfo(name)
            member.size = len(body)
            archive.addfile(member, io.BytesIO(body))
    out = tmp_path / 'out'
    out.mkdir()
    done = subprocess.run([sys.executable, '-c', image_trial.EXTRACT, str(backup), str(out), *image_trial.SECRETS],
                          check=True, capture_output=True, text=True)
    assert json.loads(done.stdout) == {'url': 'https://app.example', 'wanted': 2}
    copied = sorted('./' + path.relative_to(out).as_posix() for path in out.rglob('*') if path.is_file())
    assert copied == sorted(files)


def test_the_copy_counts_a_running_adventure_only_in_the_registry_wal(tmp_path):
    live = tmp_path / 'live'
    live.mkdir()
    db = wal_only_rows(live / 'app.sqlite', 'adventures', ('id', 'archived', 'desired_state', 'state'),
                       [('a', 0, 'running', 'stopped')])
    (live / 'manager.json').write_text('{}', encoding='utf-8')
    backup = tmp_path / 'cold.tar.gz'
    with tarfile.open(backup, 'w:gz') as archive:
        for name in ('app.sqlite', 'app.sqlite-wal', 'manager.json'):
            archive.add(live / name, f'./app/{name}')
    db.close()
    out = tmp_path / 'out'
    out.mkdir()
    done = subprocess.run([sys.executable, '-c', image_trial.EXTRACT, str(backup), str(out), *image_trial.SECRETS],
                          check=True, capture_output=True, text=True)
    assert json.loads(done.stdout)['wanted'] == 1


def gen2_bundle(root, game, schema=None):
    from pokesim.gen2.data import write_bundle
    raw = {'game': game, **{name: {} for name in ('species', 'moves', 'maps', 'charmap', 'item_attributes', 'items',
                                                  'types', 'events', 'map_ids', 'symbols', 'collisions',
                                                  'permissions')}}
    write_bundle(root, game, raw)
    if schema is not None:
        manifest = root / 'gen2' / game / 'manifest.json'
        manifest.write_text(json.dumps({**json.loads(manifest.read_text(encoding='utf-8')), 'schema': schema}), encoding='utf-8')


def game_data_check(app, source=None):
    done = subprocess.run([sys.executable, '-c', image_trial.GAME_DATA, str(app), *([str(source)] if source else [])],
                          check=True, capture_output=True, text=True)
    return json.loads(done.stdout)


def test_the_trial_stops_before_it_starts_when_a_game_lacks_the_data_the_candidate_wants(tmp_path):
    from pokesim import game_data
    from pokesim.gen2.data import SCHEMA, GameData
    app = tmp_path / 'app'
    app.mkdir()
    db = sqlite3.connect(app / 'app.sqlite')
    db.execute('CREATE TABLE adventures (id TEXT, version TEXT, archived INTEGER, desired_state TEXT)')
    db.executemany('INSERT INTO adventures VALUES (?, ?, ?, ?)', [
        ('a', 'gold', 0, 'running'), ('b', 'crystal', 0, 'running'), ('c', 'silver', 0, 'stopped'),
        ('d', 'red', 0, 'running')])
    db.commit()
    db.close()
    reference = app / 'assets' / 'reference' / game_data.SOURCE_REVISION
    gen2_bundle(reference, 'gold')
    gen2_bundle(reference, 'crystal', schema=SCHEMA - 1)
    # Stopped Silver needs nothing, Gold already passes, Crystal holds the older schema.
    assert game_data_check(app) == {'schema': SCHEMA, 'copied': [], 'missing': ['crystal']}
    stale = tmp_path / 'stale'
    gen2_bundle(stale, 'crystal', schema=SCHEMA - 1)
    assert game_data_check(app, stale)['missing'] == ['crystal']
    fresh = tmp_path / 'fresh'
    gen2_bundle(fresh, 'crystal')
    assert game_data_check(app, fresh) == {'schema': SCHEMA, 'copied': ['crystal'], 'missing': []}
    assert GameData.load(reference, 'crystal').game == 'crystal'
    assert game_data_check(app) == {'schema': SCHEMA, 'copied': [], 'missing': []}


def test_a_run_missing_game_data_never_starts_the_container(tmp_path, monkeypatch):
    commands = []
    monkeypatch.setattr(image_trial, 'under_heavy_gate', lambda script, argv: None)
    monkeypatch.setattr(image_trial, 'full_sha', lambda ref: 'a' * 40)
    monkeypatch.setattr(image_trial, 'image_tag', lambda sha: ('pokesim:0.7.0-local-aaaaaaa', '0.7.0', '7'))
    monkeypatch.setattr(image_trial, 'build', lambda *args: 'sha256:built')
    monkeypatch.setattr(image_trial, 'extract', lambda *args: {'url': 'https://app.example', 'wanted': 7})
    monkeypatch.setattr(image_trial, 'install_game_data',
                        lambda tag, work, data: {'schema': 7, 'copied': [], 'missing': ['crystal', 'gold']})
    monkeypatch.setattr(image_trial.subprocess, 'run',
                        lambda command, **kwargs: commands.append(command) or SimpleNamespace(stdout='', returncode=0))
    args = SimpleNamespace(candidate='main', backup=tmp_path / 'cold.tar.gz', work=tmp_path / 'work', minutes=30,
                           game_data=None, argv=[])
    with pytest.raises(SystemExit, match='crystal, gold need Gen II game data with schema 7'):
        image_trial.run(args)
    assert not [command for command in commands if 'compose' in command]
    # The folder names its run's commit, which a deploy's cleanup reads before it removes the folder.
    assert (tmp_path / 'work' / 'commit').read_text(encoding='utf-8') == 'a' * 40 + '\n'


def stopped_trial(tmp_path, monkeypatch, containers=''):
    """Run a trial up to its game data check, with docker faked."""
    commands = []
    monkeypatch.setenv('LIVE_SOAK_ROOT', str(tmp_path / 'soak'))
    monkeypatch.setattr(image_trial, 'under_heavy_gate', lambda script, argv: None)
    monkeypatch.setattr(image_trial, 'full_sha', lambda ref: 'a' * 40)
    monkeypatch.setattr(image_trial, 'image_tag', lambda sha: ('pokesim:0.7.0-local-aaaaaaa', '0.7.0', '7'))
    monkeypatch.setattr(image_trial, 'build', lambda *args: 'sha256:built')
    monkeypatch.setattr(image_trial, 'extract', lambda *args: {'url': 'https://app.example', 'wanted': 7})
    monkeypatch.setattr(image_trial, 'install_game_data', lambda tag, work, data: {'schema': 7, 'missing': ['gold']})

    def run(command, **kwargs):
        commands.append(command)
        if 'rm' in command and command[command.index('rm') - 1] == '--entrypoint':
            shutil.rmtree(tmp_path / 'work')
        return SimpleNamespace(stdout=containers if command[:2] == ['docker', 'ps'] else '', returncode=0)

    monkeypatch.setattr(image_trial.subprocess, 'run', run)
    args = SimpleNamespace(candidate='main', backup=tmp_path / 'cold.tar.gz', work=tmp_path / 'work', minutes=30,
                           game_data=None, argv=[])
    with pytest.raises(SystemExit) as stopped:
        image_trial.run(args)
    return str(stopped.value), commands


def test_a_folder_a_failed_trial_left_is_emptied_before_the_next_trial(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    (work / 'trial').mkdir(parents=True)
    (work / 'commit').write_text('b' * 40 + '\n', encoding='utf-8')
    (work / 'app.sqlite').write_bytes(b'left by a failed trial')
    stopped, commands = stopped_trial(tmp_path, monkeypatch)
    assert 'gold need Gen II game data' in stopped
    assert not (work / 'app.sqlite').exists()
    assert (work / 'commit').read_text(encoding='utf-8') == 'a' * 40 + '\n'


@pytest.mark.parametrize('owner, containers, problem', [(None, '', 'is not empty'),
                                                        ('smoke', '', 'is not empty'),
                                                        ('trial', 'f00d\n', 'container is left from another trial')])
def test_a_folder_the_trial_did_not_make_or_a_left_container_still_refuses(tmp_path, monkeypatch, owner, containers,
                                                                           problem):
    work = tmp_path / 'work'
    work.mkdir()
    (work / 'notes.txt').write_text('mine', encoding='utf-8')
    if owner:
        (work / 'commit').write_text('b' * 40 + '\n', encoding='utf-8')
    if owner == 'smoke':
        (work / 'owner.json').write_text('{"kind": "smoke"}', encoding='utf-8')
    stopped, commands = stopped_trial(tmp_path, monkeypatch, containers)
    assert problem in stopped
    assert (work / 'notes.txt').exists()


@pytest.fixture
def reports(tmp_path, monkeypatch):
    monkeypatch.setenv('LIVE_SOAK_REPORTS', str(tmp_path))
    monkeypatch.setattr(image_trial, 'image_id', lambda tag: 'sha256:built')
    (tmp_path / 'image-trial').mkdir()
    return tmp_path / 'image-trial'


SHA = 'a' * 40


def checked(reports, **fields):
    report = {'commit': SHA, 'passed': True, 'finished': time.time() - 3600, 'image_id': 'sha256:built',
              'compose_sha256': 'c' * 64, **fields}
    (reports / f'{SHA}.json').write_text(json.dumps(report), encoding='utf-8')
    return image_trial.check(SimpleNamespace(sha=SHA, tag='pokesim:0.7.0-local-aaaaaaa', public=False))


def test_a_fresh_passing_trial_of_the_same_image_lets_the_deploy_on(reports, capsys):
    assert checked(reports) == 0
    assert capsys.readouterr().out == 'c' * 64 + '\n'


@pytest.mark.parametrize(('fields', 'message'), [
    ({'passed': False, 'problems': ['1 error lines']}, 'did not pass (1 problems)'),
    ({'finished': time.time() - 2 * 86400}, 'over a day old'),
    ({'image_id': 'sha256:other'}, 'not the image the trial'),
    ({'commit': 'b' * 40}, 'no report for aaaaaaa'),
])
def test_a_failed_stale_or_other_trial_stops_the_deploy(reports, capsys, fields, message):
    assert checked(reports, **fields) == 1
    captured = capsys.readouterr()
    assert captured.out == ''
    assert message in captured.err


@pytest.mark.parametrize(('seconds', 'public', 'code'), [(600, False, 0), (600, True, 1), (1800, True, 0)])
def test_only_a_public_release_needs_the_long_trial(reports, capsys, seconds, public, code):
    checked(reports, seconds=seconds)
    capsys.readouterr()
    assert image_trial.check(SimpleNamespace(sha=SHA, tag='pokesim:0.7.0-local-aaaaaaa', public=public)) == code
    assert ('run it again with --minutes 30' in capsys.readouterr().err) is bool(code)


@pytest.mark.parametrize(('fields', 'plays'), [
    ({}, False), ({'seconds': 600}, True), ({'passed': False}, True), ({'finished': time.time() - 2 * 86400}, True)])
def test_a_commit_with_the_tree_of_one_that_played_takes_over_its_trial(tmp_path, reports, monkeypatch, fields, plays):
    checked(reports, **{'seconds': 1800, 'work': '/work', **fields})
    merged, tag = 'b' * 40, 'pokesim:0.7.0-local-bbbbbbb'
    monkeypatch.setattr(live_soak, 'git_tree', lambda commit: 'one tree')
    monkeypatch.setattr(image_trial, 'full_sha', lambda ref: merged)
    monkeypatch.setattr(image_trial, 'image_tag', lambda sha: (tag, '0.7.0', '7'))
    monkeypatch.setattr(image_trial, 'build', lambda *args: 'sha256:built')
    monkeypatch.setattr(image_trial, 'run', lambda args: 7)
    code = image_trial.main(['run', '--candidate', 'main', '--backup', str(tmp_path / 'cold.tar.gz'),
                             '--work', str(tmp_path / 'work'), '--minutes', '30'])
    assert code == (7 if plays else 0)
    assert plays or image_trial.check(SimpleNamespace(sha=merged, tag=tag, public=True)) == 0


def test_a_changed_compose_file_is_the_one_the_trial_runs_and_names(tmp_path, reports, monkeypatch):
    monkeypatch.setattr(image_trial, 'under_heavy_gate', lambda script, argv: None)
    monkeypatch.setattr(image_trial, 'full_sha', lambda ref: SHA)
    monkeypatch.setattr(image_trial, 'image_tag', lambda sha: ('pokesim:0.7.0-local-aaaaaaa', '0.7.0', '7'))
    monkeypatch.setattr(image_trial, 'build', lambda *args: 'sha256:built')
    monkeypatch.setattr(image_trial, 'install_game_data', lambda *args: {'schema': 7, 'copied': [], 'missing': []})
    work = tmp_path / 'work'

    def extract(tag, backup, folder):
        (folder / 'compose.yaml').write_text('old', encoding='utf-8')
        return {'url': 'https://app.example', 'wanted': 7}

    monkeypatch.setattr(image_trial, 'extract', extract)
    changed, steps = tmp_path / 'changed.yaml', []

    def docker(command, **kwargs):
        step = next((word for word in ('stop', 'logs', 'down') if word in command), None)
        steps.append(step)
        if step == 'logs' and 'stop' in steps[-3:]:
            kwargs['stdout'].write(trial_log())
        return SimpleNamespace(stdout='f00d' if 'pokesim' in command else '', returncode=0)

    monkeypatch.setattr(image_trial.subprocess, 'run', docker)
    for given, text in ((None, b'old'), (changed, b'with a pages mount')):
        changed.write_bytes(b'with a pages mount')
        shutil.rmtree(work, ignore_errors=True)
        image_trial.run(SimpleNamespace(candidate='main', backup=tmp_path / 'cold.tar.gz', work=work, minutes=0,
                                        game_data=None, compose=given, argv=[]))
        assert (work / 'trial' / 'compose.yaml').read_bytes() == text
        report = json.loads((reports / f'{SHA}.json').read_text(encoding='utf-8'))
        assert report['compose_sha256'] == hashlib.sha256(text).hexdigest()
        # The summary the app writes as it stops counts too.
        assert steps[-4:] == ['logs', 'stop', 'logs', 'down'] and report['trades']['lines'] == 1
