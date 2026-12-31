from dataclasses import asdict, replace

import pytest

from pokesim.pcvalue import WEIGHTS
from pokesim.policies.strategic import StrategicPolicy
from pokesim.rewards import mark
from pokesim.runtime import preparation
from pokesim.trade.preferences import identity
from test_duplicates import snapshot, stored
from test_preparation import participant, storage_menu, storage_party, storage_step
from test_strategy import menu
from shortcut_fakes import record_all


def full_storage(snap, candidate):
    copies = (replace(candidate, level=1), stored(1, trainer_id=102, level=2),
              stored(2, trainer_id=103, level=3, dvs=(0,) * 5))
    return replace(snapshot(copies, party=storage_party()), map=snap.map, x=snap.x, y=snap.y,
                   textbox=True, box_counts=(20,) * 12, boxed_pokemon=((153, 20),) * 20)


def own_policy(emu):
    if not isinstance(emu.policy, StrategicPolicy):
        emu.policy = StrategicPolicy(7)
        emu.store.attach(emu.policy)
    return emu.policy


def begin_cleanup(emu, snap, candidate, monkeypatch):
    # As if a wild Bulbasaur could be caught again (pcvalue.scarce).
    monkeypatch.setattr('pokesim.policies.team.hard_to_get', lambda version: {})
    own_policy(emu)
    recorders = record_all(monkeypatch)
    preparation.begin(emu, identity(asdict(candidate)), 'transaction-1')
    full = full_storage(snap, candidate)
    emu.store.set_trade_preference(identity(asdict(full.stored_details[1])), {'state': 'locked'})
    controller = emu.preparation
    assert storage_step(controller, full, storage_menu(2)) == 'a'
    recorder = recorders(controller.storage_cleanup.shortcut)
    assert recorder.last.kind == 'release_pokemon' and recorder.last.position == 2
    # The best that stays is in the party.
    assert emu.policy.released_note[1].endswith('. It was Lv 3 and one at Lv 50 stays')
    return controller, full, recorder


def test_cleanup_reserves_offer_and_existing_lock_before_selecting_spare(participant, monkeypatch):
    emu, snap, candidate = participant
    controller, full, _ = begin_cleanup(emu, snap, candidate, monkeypatch)
    assert controller.storage_cleanup._release_target(full) == (0, 2)
    preferences = controller._storage_preferences()
    assert preferences[controller.state['trade_key']]['state'] == 'offered'
    assert preferences[identity(asdict(full.stored_details[1]))]['state'] == 'locked'
    assert emu.store.trade_preferences().get(controller.state['trade_key']) is None


def test_release_in_progress_rechecks_exact_safe_individual(participant, monkeypatch):
    emu, snap, candidate = participant
    controller, full, _ = begin_cleanup(emu, snap, candidate, monkeypatch)
    runner = controller.storage_cleanup.shortcut
    emu.store.set_trade_preference(identity(asdict(full.stored_details[2])), {'state': 'locked'})
    assert storage_step(controller, full, storage_menu(2)) == 'b'
    assert not runner.active
    assert storage_step(controller, full, storage_menu(2)) is None
    assert 'no unprotected spare duplicate' in emu.store.get(preparation.KEY)['error']


CHARMANDER, EKANS, SANDSHREW, RATTATA, PIDGEY = 0xB0, 0x6C, 0x60, 0xA5, 0x24
RARE, COMMON = (15, 15, 15, 15, 14), (9, 8, 9, 8, 7)


def full_of(snap, *copies):
    return replace(snapshot(copies, party=storage_party()), map=snap.map, x=snap.x, y=snap.y, textbox=True,
                   box_counts=(20,) * 12, boxed_pokemon=((153, 20),) * 20)


def in_training(policy, mon):
    policy.collection.project = {'method': 'train', 'parent': mon.species, 'trainee_key': identity(asdict(mon))}


PROTECTED = {
    'a League reward': (100, lambda policy, mon: setattr(
        policy, 'league_marks', lambda: frozenset({mark(mon.trainer_id, mon.dvs)}))),
    'a linked game lacks it': (100, lambda policy, mon: setattr(policy.collection, 'peer_demand', {19: 1})),
    'in training': (60, in_training)}


@pytest.mark.parametrize('level,protect', PROTECTED.values(), ids=PROTECTED)
def test_making_room_keeps_what_the_games_own_policy_keeps(participant, monkeypatch, level, protect):
    monkeypatch.setattr('pokesim.pcvalue.TRADE_STOCK', 0)
    # A reward adds no points, so this shows whether the rating knows it for one.
    monkeypatch.setitem(WEIGHTS, 'reward', 500)
    emu, snap, candidate = participant
    policy, recorders = own_policy(emu), record_all(monkeypatch)
    second = stored(2, trainer_id=103, species=RATTATA, level=level, dvs=COMMON)
    # As many other spares as one visit takes, all rarer than the second Rattata.
    others = [stored(3 + n, trainer_id=104 + n, species=PIDGEY, level=level, dvs=(13, 13, 13, 13, n)) for n in range(11)]
    full = full_of(snap, candidate, stored(1, trainer_id=102, species=RATTATA, level=100, dvs=RARE), second, *others)

    def goes(name):
        preparation.begin(emu, identity(asdict(candidate)), name)
        assert storage_step(emu.preparation, full, storage_menu(2)) == 'a'
        position = recorders(emu.preparation.storage_cleanup.shortcut).last.position
        preparation.cancel(emu, name)
        return position
    assert goes('transaction-1') == 2
    protect(policy, second)
    assert goes('transaction-2') > 2


@pytest.mark.parametrize('version,position', [('red', 3), ('blue', 1)])
def test_making_room_knows_what_this_version_catches_again(participant, monkeypatch, version, position):
    """Red has Ekans in the grass and Blue has Sandshrew, so that one's double goes before the one kept for trades."""
    monkeypatch.setattr('pokesim.pcvalue.TRADE_STOCK', 1)
    emu, snap, candidate = participant
    policy, recorders = own_policy(emu), record_all(monkeypatch)
    policy.collection.version = version
    full = full_of(snap, candidate, *(stored(place, trainer_id=101 + place, species=species, dvs=dvs) for place, species, dvs in (
        (1, SANDSHREW, COMMON), (2, SANDSHREW, RARE), (3, EKANS, COMMON), (4, EKANS, RARE))))
    preparation.begin(emu, identity(asdict(candidate)), 'transaction-1')
    assert storage_step(emu.preparation, full, storage_menu(2)) == 'a'
    assert recorders(emu.preparation.storage_cleanup.shortcut).last.position == position


@pytest.mark.parametrize('ends', ['cancelled', 'finished'])
def test_making_room_leaves_nothing_on_the_games_own_policy(participant, monkeypatch, ends):
    emu, snap, candidate = participant
    policy = own_policy(emu)

    def standing():
        kept = {f'{type(part).__name__}.{name}': repr(value) for part in (policy, policy.pc, policy.collection)
                for name, value in vars(part).items() if not name.startswith('_')}
        # The journal quotes the last release from here.
        del kept['StrategicPolicy.released_note']
        return kept
    before = standing()
    controller, full, recorder = begin_cleanup(emu, snap, candidate, monkeypatch)
    if ends == 'finished':
        recorder.finish()
        freed = replace(full, box_counts=(19,) + (20,) * 11, boxed_pokemon=full.boxed_pokemon[:19], textbox=False)
        storage_step(controller, freed, bytearray(65536))
        assert controller.storage_cleanup is None
    assert standing() == before
    if ends == 'cancelled':
        preparation.cancel(emu, 'transaction-1')
    # The Pokémon the trade sends is an ordinary spare again.
    assert policy._release_target(full) == (0, 0)


def test_one_freed_slot_closes_cleanup_before_normal_deposit(participant, monkeypatch):
    emu, snap, candidate = participant
    controller, full, recorder = begin_cleanup(emu, snap, candidate, monkeypatch)
    recorder.finish()
    freed = replace(full, box_counts=(19,) + (20,) * 11,
                    boxed_pokemon=full.boxed_pokemon[:19])
    assert storage_step(controller, freed, storage_menu(2)) == 'b'
    assert controller.storage_cleanup is not None
    overworld = replace(freed, textbox=False)
    assert storage_step(controller, overworld, bytearray(65536)) == 'up'
    assert controller.storage_cleanup is None
    assert storage_step(controller, freed, storage_menu(1)) == 'a'
    assert controller.operation == 'deposit'


def test_only_offered_spare_and_unique_pokemon_are_never_released(participant):
    emu, snap, candidate = participant
    own_policy(emu)
    preparation.begin(emu, identity(asdict(candidate)), 'transaction-1')
    unique = stored(1, trainer_id=102, species=0xB0)
    full = replace(snapshot((candidate, unique), party=storage_party()),
                   map=snap.map, x=snap.x, y=snap.y, textbox=True,
                   box_counts=(20,) * 12, boxed_pokemon=((153, 20),) * 20)
    assert storage_step(emu.preparation, full, storage_menu(2)) is None
    assert 'no unprotected spare duplicate' in emu.store.get(preparation.KEY)['error']


def test_a_full_game_offers_only_what_leaves_it_a_spare_to_let_go(participant, monkeypatch):
    from types import SimpleNamespace
    from pokesim.runtime.participant import Participant
    monkeypatch.setattr('pokesim.policies.team.hard_to_get', lambda version: {})
    emu, snap, candidate = participant
    own_policy(emu)
    full = full_storage(snap, candidate)
    owner = Participant(SimpleNamespace(store=emu.store, emulator=emu), SimpleNamespace(adventure_id='blue', generation=1))
    names = [identity(asdict(mon)) for mon in full.stored_details]

    def offered(now):
        emu.snapshot, emu.status = now, lambda: {'game': now.to_dict()}
        return {mon['trade_key'] for mon in owner.inventory()['offers']}

    def prepares(name):
        return preparation.Preparation(emu, {'trade_key': name})._release_choice(emu.snapshot, frozenset(), None) is not None

    assert names[0] in offered(full) and all(map(prepares, offered(full)))
    for name in names[1:]:
        emu.store.set_trade_preference(name, {'state': 'locked'})
    # The first is the one spare that may go, and its own preparation keeps it.
    assert names[0] not in offered(full) and not prepares(names[0])
    assert not owner.inventory()['trade_blocked']
    # With a free slot nothing has to go.
    assert names[0] in offered(replace(full, box_counts=(20,) * 11 + (19,)))


def test_a_pc_nothing_can_be_released_from_is_sealed_for_offers(participant):
    emu, snap, candidate = participant
    own_policy(emu)
    emu.snapshot = full = full_storage(snap, candidate)
    assert preparation.room_for(emu, {})(None)
    locked = {identity(asdict(mon)): {'state': 'locked'} for mon in full.stored_details}
    assert not preparation.room_for(emu, locked)(None)
    emu.snapshot = replace(full, box_counts=(19,) + (20,) * 11, boxed_pokemon=full.boxed_pokemon[:19])
    assert preparation.room_for(emu, locked)(None)
