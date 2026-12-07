import io
from contextlib import closing
from pathlib import Path

import pytest

from pokesim.shiny import KEY, fresh, is_shiny, shiny_bytes, ShinyTracker, record, status
from pokesim.store import Store
from pokesim.trade.worth import spares


def test_every_dv_combination_matches_gen2_rule():
    for first in range(256):
        for second in range(256):
            attack, defense, speed, special = first >> 4, first & 15, second >> 4, second & 15
            expected = defense == speed == special == 10 and attack in (2,3,6,7,10,11,14,15)
            assert shiny_bytes(bytes((first, second))) == expected
            assert is_shiny({'dvs': (0,attack,defense,speed,special)}) == expected
    for dvs in (None, [], [0,True,10,10,10], [0,18,10,10,10], ['0',2,10,10,10]):
        assert not is_shiny({'dvs': dvs})


def test_a_shiny_spare_goes_only_after_every_plain_spare():
    shiny = dict(species=165, level=5, dvs=(0,2,10,10,10), stat_exp=(0,)*5, moves=(1,), box=1, position=1)
    better = {**shiny, 'level': 50, 'dvs': (15,)*5, 'position': 2}
    plain = {**shiny, 'level': 30, 'dvs': (9,)*5, 'position': 3}
    twin = {**shiny, 'position': 4}
    # One shiny is the best copy and the perfect one the rarest, so the second shiny is the spare.
    line = spares([], [shiny, better, plain, twin], {'version': 'gold'})
    assert len(line) == 2 and line[0] == plain and line[1] in (shiny, twin)


def test_receipts_survive_reopen_without_double_counting(tmp_path):
    with closing(Store(tmp_path)) as store:
        tracker = ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
        for _ in range(2):
            with store.lock, store.db:
                record(store.db, 'seen', 'encounter', 25)
                record(store.db, 'acquired', 'capture', 25)
        assert status(store)['seen'] == status(store)['acquired'] == 1
    with closing(Store(tmp_path)) as store:
        tracker = ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
        with store.lock, store.db:
            record(store.db, 'seen', 'encounter', 25)
            record(store.db, 'acquired', 'capture', 25)
        assert status(store)['seen'] == status(store)['acquired'] == 1
        store.restart(1, {KEY: fresh(tracker.supported)})
        ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
        assert status(store)['seen'] == 0


def test_verified_cartridge_hook_attaches_without_changing_game_ram(tmp_path):
    rom = Path('roms/pokered.gb')
    if not rom.is_file():
        pytest.skip('Private ROM unavailable')
    from pokecore.emulator import Emulator as PyBoy
    store = Store(tmp_path)
    pb = PyBoy(str(rom), window='null', ram_file=io.BytesIO(bytes(32768)))
    try:
        before = bytes(pb.memory[0xc000:0xe000])
        ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a').attach(pb)
        assert bytes(pb.memory[0xc000:0xe000]) == before
    finally:
        pb.stop(save=False)
        store.close()


def test_verified_encounter_receipts_ignore_trainers_transform_and_replays(tmp_path):
    from types import SimpleNamespace
    with closing(Store(tmp_path)) as store:
        tracker = ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
        memory = bytearray(65536)
        pb = SimpleNamespace(memory=memory)
        memory[0xcfe5] = 153
        memory[0xcff1:0xcff3] = bytes((0x2a, 0xaa))
        memory[0xd057] = 2
        tracker.encounter(pb)
        assert status(store)['seen'] == 0
        memory[0xd057], memory[0xd069] = 1, 8
        tracker.encounter(pb)
        assert status(store)['seen'] == 0
        memory[0xd069] = 0
        tracker.encounter(pb)
        tracker.encounter(pb)
        assert status(store)['seen'] == 1
        assert status(store)['seen_species'] == [1]
        memory[0xc000] = 1
        tracker.encounter(pb)
        assert status(store)['seen'] == 2


def test_shiny_capture_priority_and_no_pause_without_supplies():
    from dataclasses import replace
    from unittest.mock import Mock
    from test_events import snap
    from test_strategy import mon
    from pokesim.emulator import Emulator
    from pokesim.policies.battle import choose_battle
    from pokesim.strategy_data import ITEMS
    me = mon(level=100, hp=300, max_hp=300, moves=(33,), pp=(35,))
    enemy = mon(level=5, hp=15, max_hp=15, moves=(), pp=())
    snapshot = snap(party=(me,), in_battle=1, enemy_shiny=True,
                    owned=frozenset({1}), items=((ITEMS['POKE_BALL'], 4),))
    choice = choose_battle(snapshot, me, enemy, 0, capture_species=1, catch_attempts=99)
    assert choice.kind == 'item' and choice.index == 0 and 'shiny' in choice.reason
    bare = replace(snapshot, items=())
    assert choose_battle(bare, me, enemy, 0, capture_species=1).kind == 'run'
    emu = _emulator()
    assert not emu._report_missed_shiny(snapshot)
    assert emu._report_missed_shiny(bare)
    assert not emu.paused
    emu._autosave.assert_not_called()


def _emulator():
    from unittest.mock import Mock
    from pokesim.emulator import Emulator
    emu = Emulator.__new__(Emulator)
    emu.manual_mode, emu.paused, emu._autosave, emu._handle_events = False, False, Mock(), Mock()
    return emu


def test_uncatchable_shiny_is_reported_once_per_battle_with_the_reason():
    from dataclasses import replace
    from pokesim.events import LOW
    from pokesim.ram import BOX_CAPACITY
    from pokesim.strategy_data import ITEMS
    from test_events import snap
    from test_strategy import mon
    me = mon(level=100, hp=300, max_hp=300, moves=(33,), pp=(35,))
    shiny = snap(party=(me,) * 6, in_battle=1, enemy_species=84, enemy_shiny=True,
                 items=((ITEMS['POKE_BALL'], 4),), boxed_pokemon=((1, 5),) * BOX_CAPACITY)
    assert not shiny.can_catch
    emu = _emulator()
    # A notice needs a watch that saw its battle begin, from a decision out of battle.
    assert not emu._report_missed_shiny(replace(shiny, in_battle=0, enemy_shiny=False, frame=shiny.frame - 60))
    for _ in range(3):
        assert emu._report_missed_shiny(shiny)
    event, = emu._handle_events.call_args[0][0]
    emu._handle_events.assert_called_once()
    assert (event.type, event.priority) == ('shiny_missed', LOW)
    assert event.title == 'Shiny Pikachu could not be caught: no storage space'
    assert not emu.paused
    # Battle over, then a new shiny without balls is a new report.
    assert not emu._report_missed_shiny(replace(shiny, in_battle=0, enemy_shiny=False))
    assert emu._report_missed_shiny(replace(shiny, party=(me,), boxed_pokemon=(), items=()))
    assert emu._handle_events.call_args[0][0][0].title == 'Shiny Pikachu could not be caught: no balls'
    assert emu._handle_events.call_count == 2


def test_shiny_notification_is_low_priority_and_informational():
    from pokesim.app.notifications import CATEGORIES
    from pokesim.events import Event, LOW
    from pokesim.notify import Ntfy
    stall = next(row for row in CATEGORIES if row[0] == 'stall')
    assert all(kind != 'shiny_missed' for kind, _ in stall[4])
    assert not any(kind == 'shiny_missed' for row in CATEGORIES for kind, _ in row[4])  # falls into "other"
    event = Event('shiny_missed', 'Shiny Pikachu could not be caught: no balls', priority=LOW)
    assert Ntfy('https://ntfy.invalid/t', min_priority=2).wants(event)
    assert not Ntfy('https://ntfy.invalid/t', min_priority=3).wants(event)
    assert not Ntfy('https://ntfy.invalid/t', min_priority=2, mute={'shiny_missed'}).wants(event)


@pytest.mark.parametrize('original,copied,expected', [
    (b'\x2a\xaa', b'\xff\xff', True),
    (b'\xff\xff', b'\x2a\xaa', False),
])
def test_transform_uses_original_dvs_for_capture_and_report(original, copied, expected):
    from dataclasses import replace
    from unittest.mock import Mock
    from pokesim.emulator import Emulator
    from pokesim.policies.battle import choose_battle
    from pokesim.ram import read_snapshot
    from pokesim.strategy_data import ITEMS
    from test_events import snap
    from test_strategy import mon
    memory = bytearray(65536)
    memory[0xd057] = 1
    memory[0xcff1:0xcff3] = original
    assert read_snapshot(memory, 0).enemy_shiny is expected
    memory[0xcceb:0xcced] = original
    memory[0xd069] = 8
    memory[0xcff1:0xcff3] = copied
    shiny = read_snapshot(memory, 1).enemy_shiny
    assert shiny is expected
    me = mon(level=100, hp=300, max_hp=300, attack=300, special=300, moves=(33,), pp=(35,))
    enemy = mon(species=76, level=20, hp=50, max_hp=50, moves=(144,), pp=(10,))
    s = snap(party=(me,), owned=frozenset(range(1, 152)), in_battle=1,
             enemy_shiny=shiny, items=((ITEMS['ULTRA_BALL'], 10),))
    assert choose_battle(s, me, enemy, 0).kind == ('item' if expected else 'fight')
    emu = _emulator()
    assert emu._report_missed_shiny(replace(s, items=())) is expected
    assert not emu.paused
    # A successful catch also sets TRANSFORMED while restoring the original DVs.
    # It must finish its dialogue even when it fills the last available slot.
    memory[0xd11c] = 76
    assert not read_snapshot(memory, 2).enemy_shiny
    memory[0xd11c] = 0
    memory[0xcf0b] = 2
    assert not read_snapshot(memory, 3).enemy_shiny
    memory[0xcf0b] = 0
    for battle in (0, 2):
        memory[0xd057] = battle
        assert not read_snapshot(memory, 3).enemy_shiny


def test_shiny_catch_receipt_counts_once_and_preserves_held_badge(tmp_path):
    from pokesim.catches import record_receipt, initialize
    from pokesim.milestones import apply
    with closing(Store(tmp_path)) as store:
        ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')
        with store.lock, store.db:
            initialize(store.db)
        for _ in range(2):
            with store.lock, store.db:
                record_receipt(store.db, 'catch', 1, shiny=True)
        payload = apply({'party': [{'dex': 1, 'dvs': (0,2,10,10,10)}]}, store)
        assert payload['party'][0]['shiny']
        assert payload['shiny']['acquired'] == payload['shiny']['held'] == 1


def test_shiny_cannot_be_offered_even_with_an_old_explicit_preference(tmp_path):
    from dataclasses import replace
    from pokesim.broker import inventory, routine
    from pokesim.trade import preferences
    from pokesim.web.pokedex import live_status
    from test_milestones import partner
    from test_events import snap
    with closing(Store(tmp_path)) as store:
        mon = replace(partner(25, 5), dvs=(0,2,10,10,10))
        payload = live_status(snap(party=(mon,)).to_dict())
        row = payload['party'][0]
        key = preferences.identity(row)
        with pytest.raises(ValueError, match='Shiny'):
            preferences.update(store, payload, key, 'offered')
        row.update(box=1, position=1, trade_preference='offered')
        payload['party'] = []
        payload['storage']['pokemon'] = [row, {**row, 'position': 2, 'dvs': (15,)*5}]
        inv = inventory.normalise('red', '', payload)
        assert not inv.tradeable
        listed = routine.listings(inv, allow_last_copies=True)
        shiny = next(mon for mon in listed if mon['shiny'])
        assert shiny['setting'] == 'first' and not shiny['perfect_dvs']


def test_npc_trader_cannot_take_shiny_partner():
    from dataclasses import replace
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.policies.progression import Goal
    from pokesim.screen import Screen
    from test_duplicates import snapshot
    from test_strategy import menu, mon
    partner = mon(trainer_id=100, dvs=(0,2,10,10,10))
    state = snapshot([], party=(partner, mon(level=80)))
    policy = StrategicPolicy(7)
    policy.goal = Goal('collect_trade', 'Trade', 'Meet the trader')
    policy.collection.project = {'method': 'trade', 'give': partner.species, 'map': state.map}
    memory = menu({1: '  BULBASAUR'}, (1, 1), top=(1, 1))
    assert policy._dispatch(state, Screen(memory), 'party', memory)[0].button == 'b'
    state = replace(state, party=(replace(partner, dvs=(8,)*5), mon(level=80)))
    assert policy._dispatch(state, Screen(memory), 'party', memory)[0].button == 'a'


def test_yellow_encounter_receipts_read_shifted_ram(tmp_path):
    from pokesim.catches import YELLOW
    from pokesim.shiny import YELLOW_SIGNATURE
    from test_yellow_memory import machine
    with closing(Store(tmp_path)) as store:
        tracker = ShinyTracker(store, YELLOW)
        assert tracker.signature == YELLOW_SIGNATURE
        red = bytearray(65536)
        red[0xcfe5] = 153
        red[0xcff1:0xcff3] = bytes((0x2a, 0xaa))
        red[0xd057] = 2
        tracker.encounter(machine(red))
        red[0xd057], red[0xd069] = 1, 8
        tracker.encounter(machine(red))
        assert status(store)['seen'] == 0
        red[0xd069] = 0
        tracker.encounter(machine(red))
        tracker.encounter(machine(red))
        assert status(store)['seen'] == 1 and status(store)['seen_species'] == [1]
        red[0xcff1:0xcff3] = bytes((0x2a, 0xab))
        red[0xc000] = 1
        tracker.encounter(machine(red))
        assert status(store)['seen'] == 1
