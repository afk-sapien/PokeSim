import hashlib
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from pokesim.audio import AudioFeed
from pokesim.emulator import Emulator
from pokesim.gen2 import sights as gen2_sights
from pokesim.planning.sights import DAY, OWN, due
from pokesim.policies import sights as gen1_sights
from pokesim.replay import rung
from pokesim.replay.profile_simulation import capture, first_visits_made, linked_game, listen
from pokesim.trade import presents
from pokesim.trade.preferences import FRIEND


def test_capture_takes_the_newest_autosave_in_the_order_the_runtime_resumes(tmp_path):
    source = tmp_path / 'source'
    (source / 'states').mkdir(parents=True)
    sqlite3.connect(source / 'pokesim.sqlite').close()
    (source / 'adventure.json').write_text(json.dumps({'settings': {'version': 'red'}}), encoding='utf-8')
    # A reward checkpoint, then a newer trade checkpoint whose name sorts before it.
    for at, name in ((1, 'auto-v1-reward-1'), (2, 'auto-v1-link-2')):
        state = source / 'states' / f'{name}.state'
        state.write_bytes(name.encode())
        state.with_suffix('.json').write_text(json.dumps({'sha256': hashlib.sha256(name.encode()).hexdigest(),
                                                          'frame': at}), encoding='utf-8')
        os.utime(state, ns=(at * 10**18, at * 10**18))
    (tmp_path / 'rom.gb').write_bytes(b'')
    (tmp_path / 'game-data').mkdir()
    capture(source, tmp_path / 'fixture', tmp_path / 'rom.gb', tmp_path / 'game-data')
    fixture = json.loads((tmp_path / 'fixture' / 'fixture.json').read_text(encoding='utf-8'))
    assert fixture['checkpoint'] == 'auto-v1-link-2.state'
    copied = sorted(path.name for path in (tmp_path / 'fixture' / 'adventure' / 'states').iterdir())
    assert copied == ['auto-v1-link-2.json', 'auto-v1-link-2.state']


@pytest.mark.parametrize('module, rows, collection, kept', [
    (gen1_sights, gen1_sights.ROWS, SimpleNamespace(sights={}), lambda collection: collection.sights),
    (gen2_sights, gen2_sights.ROWS, {}, lambda collection: collection['sights'])])
def test_an_ordinary_hour_has_no_visit_and_the_next_comes_a_day_later(monkeypatch, module, rows, collection, kept):
    monkeypatch.setattr(module, 'ROWS', rows)
    now = 100 * DAY
    assert due(rows, {}, now)[0].first
    first_visits_made(SimpleNamespace(collection=collection), now)
    assert not due(rows, kept(collection), now + DAY // 24)
    assert not {row.key for row in due(rows, kept(collection), now + DAY - 1)} - OWN
    assert not due(rows, kept(collection), now + DAY)[0].first


@pytest.mark.parametrize('collection, played, read', [
    (SimpleNamespace(), lambda policy: policy.collection, lambda collection: collection.present),
    ({}, lambda policy: policy, lambda collection: collection['present'])])
def test_a_linked_hour_starts_a_game_day_after_the_last_trade(collection, played, read):
    arrived = {'old': {'state': FRIEND, 'place': 1}, 'new': {'state': FRIEND, 'place': 2}}
    policy = SimpleNamespace(collection=collection)
    played(policy).trade_preferences = lambda: arrived
    now = 100 * DAY
    linked_game(policy, now)
    saved = read(collection)
    assert played(policy).peers and presents.due(saved, now) and not presents.due(saved, now - 1)
    # The first decision keeps the record.
    assert presents.watched(saved, arrived, now) is saved


@pytest.mark.parametrize('name, visited', [('post_game', True), ('red', False), ('league_first', False)])
def test_the_gate_plays_a_rung_after_the_champion_with_its_first_visits_made(tmp_path, monkeypatch, name, visited):
    (tmp_path / 'ladder.json').write_text(json.dumps({'rom_sha1': 'a', 'randomizer': '', 'generation': 1}), encoding='utf-8')
    asked = []
    monkeypatch.setattr(rung, '_cartridges', lambda folder: {'a': tmp_path / 'rom.gb'})
    monkeypatch.setattr(rung, 'prepare', lambda rom, code: (None, code))
    monkeypatch.setattr(rung, 'shares', lambda result: {})
    monkeypatch.setattr(rung, 'run_one', lambda args, watch: asked.append(args.visited) or {
        'frames': 1, 'errors': 0, 'story': [], 'invariants': {}})
    rung.gate_rung(SimpleNamespace(ladder=tmp_path, rung=name, roms=tmp_path, out=tmp_path / 'out', data_root=None, frames=1,
                                   seed=7, quiet=1, battle_minutes=1))
    assert asked == [visited]


def test_audio_mode_reads_the_feed_as_the_page_does():
    emu = Emulator.__new__(Emulator)
    emu.speed, emu.paused, emu.manual_mode = 1, False, False
    emu.audio = AudioFeed()
    sequence = listen(emu, -1)
    assert sequence == 0
    assert emu.audio.active()
    emu.audio.publish(b'ab')
    assert listen(emu, sequence) == 1
