"""Every record a run writes names the cartridge bytes it booted, and every load refuses other bytes.

A patched adventure boots its clean ROM patched in memory, so the clean ROM's SHA-1 names both the clean
and the patched cartridge. The sha256 of the booted bytes tells them apart. A record from before it
was kept loads as before, with one line saying its cartridge bytes are unverified.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

from pokecore.emulator_state import checkpoint_metadata
import pytest

from pokesim import randomized
from pokesim.adapter import Gen1Adapter
from pokesim.cartridges import check_bytes
from pokesim.checkpoints import CheckpointStore, write_bundle
from pokesim.gen2.adapter import Gen2Adapter
from pokesim.replay.profile_simulation import capture
from pokesim.runtime.manifest import checkpoint_manifest

ROOT = Path(__file__).resolve().parents[1]
ROM = Path(os.environ.get('ROM_PATH', ROOT / 'roms' / 'pokered.gb'))
RED = 'ea9bcae617fdf159b045185467ae58b2e4a48b9a'
CLEAN, PATCHED = 'c' * 64, 'p' * 64


class Policy:
    def state_dict(self):
        return {}


def manifest(**fields):
    return dict(checkpoint_metadata(), rom_sha1=RED, frame=0, policy='strategic', policy_state={}, run_memory={},
                **fields)


def test_a_manifest_names_the_bytes_the_run_booted():
    written = checkpoint_manifest(Policy(), rom_sha1=RED, rom_sha256=PATCHED, frame=3)
    assert written['rom_sha1'] == RED and written['rom_sha256'] == PATCHED


def test_a_load_on_other_bytes_is_refused_with_both_hashes_and_the_way_to_give_the_settings():
    with pytest.raises(ValueError) as refused:
        check_bytes(manifest(rom_sha256=PATCHED), CLEAN)
    assert PATCHED in str(refused.value) and CLEAN in str(refused.value) and '--adventure' in str(refused.value)
    check_bytes(manifest(rom_sha256=CLEAN), CLEAN)


@pytest.mark.parametrize('generation', (1, 2))
def test_each_generation_refuses_a_checkpoint_from_other_bytes(generation):
    if generation == 1:
        adapter = Gen1Adapter(b'', RED)
    else:
        adapter = Gen2Adapter.__new__(Gen2Adapter)
        adapter.sha1 = RED
    adapter.rom_sha256 = CLEAN
    extra = {'generation': 2} if generation == 2 else {}
    with pytest.raises(ValueError, match=PATCHED):
        adapter.check(manifest(rom_sha256=PATCHED, **extra))
    adapter.check(manifest(rom_sha256=CLEAN, **extra))


def test_an_older_record_loads_with_one_line_saying_its_bytes_are_unverified(caplog):
    older = manifest(sha256='a' * 64)
    with caplog.at_level(logging.INFO, logger='pokesim.cartridges'):
        check_bytes(older, CLEAN)
        check_bytes(older, CLEAN)
    lines = [record.getMessage() for record in caplog.records if 'unverified' in record.getMessage()]
    assert len(lines) == 1


def test_a_stall_report_names_the_cartridge_beside_the_clean_rom(tmp_path):
    before = CheckpointStore(tmp_path / 'states').write_checkpoint(b'before', manifest(rom_sha256=PATCHED))
    folder = write_bundle(tmp_path / 'stall', b'noticed', manifest(rom_sha256=PATCHED), {'kind': 'quiet'}, None, before)
    report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
    assert report['rom_sha1'] == RED and report['rom_sha256'] == PATCHED


def test_a_fixture_names_the_cartridge_its_checkpoint_was_played_on(tmp_path):
    source = tmp_path / 'source'
    (source / 'states').mkdir(parents=True)
    import sqlite3
    sqlite3.connect(source / 'pokesim.sqlite').close()
    (source / 'adventure.json').write_text(json.dumps({'settings': {'version': 'red'}}), encoding='utf-8')
    state = source / 'states' / 'auto-v1-1.state'
    state.write_bytes(b'save')
    state.with_suffix('.json').write_text(json.dumps(dict(manifest(rom_sha256=PATCHED),
                                                          sha256=hashlib.sha256(b'save').hexdigest())),
                                          encoding='utf-8')
    (tmp_path / 'rom.gb').write_bytes(b'')
    (tmp_path / 'game-data').mkdir()
    capture(source, tmp_path / 'fixture', tmp_path / 'rom.gb', tmp_path / 'game-data')
    fixture = json.loads((tmp_path / 'fixture' / 'fixture.json').read_text(encoding='utf-8'))
    assert fixture['rom_sha1'] == RED and fixture['rom_sha256'] == PATCHED


def adventure(tmp_path, code):
    path = tmp_path / 'adventure.json'
    path.write_text(json.dumps({'settings': {'version': 'red', 'randomizer': code}}), encoding='utf-8')
    return path


def test_an_adventure_with_a_clean_cartridge_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(randomized.ENV, raising=False)
    assert randomized.use_adventure(adventure(tmp_path, ''), tmp_path / 'missing.gb') is None
    assert randomized.ENV not in os.environ


def test_a_patched_adventure_is_refused_once_the_tables_are_loaded_and_its_code_stays_out(tmp_path, monkeypatch):
    import pokesim.strategy_data  # noqa: F401  the tables a test process has already read
    monkeypatch.delenv(randomized.ENV, raising=False)
    with pytest.raises(ValueError) as refused:
        randomized.use_adventure(adventure(tmp_path, 'PSR1-RED-W-4242'), ROM)
    assert '4242' not in str(refused.value) and randomized.ENV not in os.environ


# A fresh interpreter, since the Gen I tables follow the settings as they load.
PATCHED_SAVE = """
import json, sys
from pathlib import Path
from pokesim import randomized
rom, settings, out = map(Path, sys.argv[1:4])
randomized.use_adventure(settings, rom)
from pokesim.runtime.headless import HeadlessRun
run = HeadlessRun(rom, seed=3)
run.tick(60)
run.save(out)
print(json.dumps({'booted': run.pb.rom_sha256}))
run.stop()
"""


@pytest.mark.skipif(not ROM.is_file() or hashlib.sha1(ROM.read_bytes()).hexdigest() != RED,
                    reason='private ROM unavailable')
def test_a_patched_save_names_its_bytes_and_a_clean_run_refuses_it(tmp_path):
    from pokesim.runtime.headless import HeadlessRun
    save = tmp_path / 'patched.state'
    env = {key: value for key, value in os.environ.items() if key not in (randomized.ENV, 'ROM_PATH')}
    done = subprocess.run([sys.executable, '-c', PATCHED_SAVE, str(ROM), str(adventure(tmp_path, 'PSR1-RED-W-4242')),
                           str(save)], env=env, capture_output=True, text=True, check=False, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-2000:]
    assert '4242' not in done.stdout + done.stderr
    booted = json.loads(done.stdout.strip().splitlines()[-1])['booted']
    clean = hashlib.sha256(ROM.read_bytes()).hexdigest()
    recorded = json.loads(save.with_suffix('.json').read_text(encoding='utf-8'))
    assert booted != clean and recorded['rom_sha256'] == booted and recorded['rom_sha1'] == RED
    with pytest.raises(ValueError) as refused:
        HeadlessRun(ROM, save, seed=3)
    assert booted in str(refused.value) and clean in str(refused.value)
