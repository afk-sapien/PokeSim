"""A full PC says that training makes room only while the Pokémon in training will let one go (pcvalue.full_text)."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim import pcvalue
from pokesim.events import HIGH
from pokesim.pcvalue import DEADLOCK, TRAINING, rate, training_makes_room
from pokesim.progress_events import Choice
from pokesim.store import Store
from test_covered_release import TRAINED, Pc
from test_release_origins import snapshot as gen1_snapshot
from test_release_origins import stored

BEST, PLAIN = (14, 15, 15, 15, 14), (9,) * 5


def full_pc():
    """A rare one in training in the party and the common level 100 of its species in the PC."""
    pc = Pc()
    rare = pc.add(60, 60, 500, role=True)
    pc.rows[0] = replace(rare, slot=None)
    pc.add(100, 50, 20)
    return pc


def test_the_goal_of_the_one_in_training_decides():
    pc = full_pc()
    rated = rate(pc.rows, pc.inputs)
    assert pcvalue.deadlocked(rated, 0)
    assert training_makes_room(rated, 0, 100)
    assert not training_makes_room(rated, 0, 99) and not training_makes_room(rated, None, None)
    # One more of a species that has no level 100 makes no room.
    pc.rows[1] = replace(pc.rows[1], group=(19, 0))
    assert not training_makes_room(rate(pc.rows, pc.inputs), 0, 100)


def emulator(generation, tmp_path, monkeypatch, training):
    fields = {'level': 100, 'stat_exp': TRAINED}
    if generation == 1:
        from pokesim.emulator import Emulator
        from pokesim.policies.strategic import StrategicPolicy
        view = gen1_snapshot([stored(0, dvs=PLAIN, **fields)], box_counts=(20,) * 12)
        member = replace(view.party[0], species=stored(0).species, dvs=BEST, level=60, trainer_id=stored(0).trainer_id)
        view, policy = replace(view, party=(member,)), StrategicPolicy(7)
        policy._release_target(view)
    else:
        from pokesim.gen2 import ledger
        from pokesim.gen2.emulator import Emulator
        from pokesim.gen2.release import release_rated
        from test_gen2_storage_ledger import Policy, mon, snapshot
        monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
        member = mon(None, box=None, dvs=BEST, level=60, dex=16)
        view, policy = snapshot([mon(0, dvs=PLAIN, **fields)], [member]), Policy()
        policy.data.encounters = [{'species': 16}]
        policy.pc_rated = lambda snapshot: release_rated(policy, snapshot)
        ledger.box_units(policy, view)
    assert policy.pc_deadlock
    store = Store(tmp_path)
    store.goal_watch = SimpleNamespace(choice=Choice(member, 0, 100) if training else None)
    emu = SimpleNamespace(policy=policy, store=store, snapshot=view, call=lambda view, timeout: view(), _headroom=lambda snapshot: 0)
    return Emulator, emu, view


@pytest.mark.parametrize('training', [True, False])
@pytest.mark.parametrize('generation', [1, 2])
def test_the_pc_page_says_what_makes_room(generation, training, tmp_path, monkeypatch):
    Emulator, emu, _ = emulator(generation, tmp_path, monkeypatch, training)
    assert Emulator.pc_values(emu)[1] == (TRAINING if training else DEADLOCK)
    emu._headroom = lambda snapshot: 1
    assert Emulator.pc_values(emu)[1] == ''


@pytest.mark.parametrize('training', [True, False])
@pytest.mark.parametrize('generation', [1, 2])
def test_the_journal_asks_the_owner_only_when_training_makes_no_room(generation, training, tmp_path, monkeypatch):
    _, emu, view = emulator(generation, tmp_path, monkeypatch, training)
    event = pcvalue.full_event(emu, view, ['Catch Mew'])
    assert event.title == ('Training makes room' if training else 'PC full')
    assert event.body.startswith(TRAINING if training else DEADLOCK) and 'Waiting for room: Catch Mew.' in event.body
    assert ('Release or unlock one' in event.body) != training and (event.priority == HIGH) != training
