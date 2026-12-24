"""tools/fresh_pass.py plays every game fresh, prints the stalls per goal and fails when a game gives up."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim.cartridges import CARTRIDGES
from tools import fresh_pass

pytestmark = pytest.mark.linux_host


@pytest.fixture
def passing(tmp_path, monkeypatch):
    """Runs the pass with each game replaced by the report ``changes`` gives it, and returns the commands."""
    roms = tmp_path / 'roms'
    roms.mkdir()
    files = {cartridge.sha1: roms / f'{cartridge.version}.gb' for cartridge in CARTRIDGES}
    monkeypatch.setattr(fresh_pass.stage_ladder, '_cartridges', lambda folder: files)
    monkeypatch.setenv(fresh_pass.HELD, '1')
    monkeypatch.setenv('POKESIM_GEN1_VARIANT', 'yellow')
    commands = {}

    def start(**changes):
        def run(command, cwd, env, stdout, stderr, check):
            folder = Path(command[command.index('snapshot') + 2])
            commands[folder.name] = command
            assert 'POKESIM_GEN1_VARIANT' not in env
            report = {'finished': True, 'game_minutes': 600, 'errors': 0, 'stalls': []}
            change = changes.get(folder.name.replace('-', '_'), {})
            if change is not None:
                (folder / 'snapshot-report.json').write_text(json.dumps(report | change), encoding='utf-8')
            return SimpleNamespace(returncode=1 if change is None else 0)
        monkeypatch.setattr(fresh_pass.subprocess, 'run', run)
        return fresh_pass.main([str(roms), str(tmp_path / 'out')]), commands
    return start


def test_the_pass_plays_eight_seeds_of_each_game_and_four_of_yellow_to_its_end(passing):
    code, commands = passing()
    assert code == 0 and len(commands) == 44
    assert {name for name in commands if name.startswith('yellow')} == {f'yellow-{seed}' for seed in range(7, 11)}
    assert {name for name in commands if name.startswith('red')} == {f'red-{seed}' for seed in range(7, 15)}
    ends = {name.split('-')[0]: command[command.index('--until') + 1] for name, command in commands.items()}
    assert ends == dict.fromkeys(('red', 'blue', 'yellow'), 'badges_8') | dict.fromkeys(
        ('gold', 'silver', 'crystal'), 'champion_first')


def test_a_stall_the_game_got_past_is_listed_under_its_goal_and_passes(passing, capsys):
    stall = {'goal': {'key': 'fish_surf'}, 'reason': 'nothing achieved for 120 game minutes'}
    code, _ = passing(red_9={'stalls': [stall, stall]}, red_10={'stalls': [stall]}, gold_7={'stalls': [{'goal': None}]})
    out = capsys.readouterr().out
    assert code == 0 and '4 stalls\n' in out
    assert f'  {"red":<8} {"fish_surf":<28} 3 in 2 games: red-10, red-9' in out
    assert f'  {"gold":<8} {"None":<28} 1 in 1 games: gold-7' in out


@pytest.mark.parametrize('change, why', [
    ({'finished': False, 'gave_up': 'too many stalls'}, 'blue-8: gave up after 600 game minutes: too many stalls'),
    ({'finished': False, 'gave_up': 'too many stalls', 'where': 'hour 10.0: goal heal'},
     'blue-8: gave up after 600 game minutes: too many stalls, at hour 10.0: goal heal'),
    ({'finished': False, 'where': 'hour 10.0: goal heal'},
     'blue-8: did not reach its end in 600 game minutes, at hour 10.0: goal heal'),
    (None, 'blue-8: exit 1 and no report'),
])
def test_a_game_that_gives_up_or_does_not_finish_or_leaves_no_report_fails_the_pass(passing, capsys, change, why):
    code, _ = passing(blue_8=change)
    out = capsys.readouterr().out
    assert code == 1 and why in out and 'blue     7 of 8 finished' in out and 'fresh pass failed' in out


def test_the_pass_refuses_a_used_folder_and_one_inside_the_checkout(passing, tmp_path):
    (tmp_path / 'out' / 'red-7').mkdir(parents=True)
    with pytest.raises(SystemExit, match='is not empty'):
        passing()
    with pytest.raises(SystemExit, match='private game data'):
        fresh_pass.main([str(tmp_path / 'roms'), str(fresh_pass.ROOT / 'runs')])


def test_a_missing_cartridge_is_named_before_anything_plays(passing, tmp_path, monkeypatch):
    monkeypatch.setattr(fresh_pass.stage_ladder, '_cartridges', lambda folder: {})
    with pytest.raises(SystemExit, match='no clean cartridge of red, blue, yellow'):
        fresh_pass.main([str(tmp_path / 'roms'), str(tmp_path / 'out')])
