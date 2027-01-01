"""A Red, Blue or Yellow game that has nothing else to give passes on an arrival, or catches a common Pokémon for it."""
import random
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from pokesim.pcvalue import rate
from pokesim.planning import jobs
from pokesim.policies import collection, presents
from pokesim.policies.collection import Collection, turn_kind, visits
from pokesim.policies.strategic import StrategicPolicy
from pokesim.ram import StoredMon
from pokesim.runtime import preparation
from pokesim.trade import friends
from pokesim.trade.preferences import FRIEND, identity, merged
from pokesim.trade.presents import DAY, HELD
from test_collection import sid
from test_managed_trade_evolutions import runtime_inventory
from test_preparation import participant  # noqa: F401  (a fixture)
from test_rotation_gen1 import COMMON, anywhere, done, later

ARRIVED = {'an arrival': {'state': FRIEND, 'place': 1}}
PIDGEY = replace(COMMON, species=sid(16), nick='')


def linked(peers=5, waited=DAY, **state):
    """A finished game with ``peers`` linked ones whose last trade is ``waited`` frames ago."""
    c, snapshot, nav = done(party=(COMMON, PIDGEY))
    c.trade_preferences = lambda: ARRIVED
    c.clock = 10 * DAY
    c.set_demand({}, peers)
    c.present = {'newest': 'an arrival', 'since': c.clock - waited, 'tried': None, 'copy': None, **state}
    return c, snapshot, nav


def hunts(c, snapshot, nav):
    options, projects, *_ = c.offers(snapshot, nav, random.Random(0))
    return [projects[option.key] for option in options if projects[option.key].get('present')]


def test_a_game_with_nothing_to_give_catches_a_common_pokemon_once_a_game_day():
    c, snapshot, nav = linked()
    found, = hunts(c, snapshot, nav)
    assert found['method'] == 'grass' and collection.dex(found['species']) in snapshot.owned
    # A visit, so it goes first and no Queue entry shows it.
    assert visits(found) and turn_kind(found) == jobs.CATCH
    c._start(snapshot, nav, found, None, None)
    assert c.present['tried'] == c.clock
    c.project = None
    assert hunts(c, snapshot, nav) == []
    c.clock += DAY
    assert hunts(c, snapshot, nav)
    c.completed_champion = False
    assert presents.offered(c, rate([])) == {}


@pytest.mark.parametrize('change', [{'peers': 0}, {'waited': DAY - 1}, {'copy': 'held', 'tried': 9 * DAY + 1}])
def test_no_present_is_caught_without_linked_games_or_before_a_quiet_game_day_or_beside_a_held_one(change):
    assert hunts(*linked(**change)) == []


def test_a_missing_entry_goes_before_a_present():
    c, snapshot, nav = linked()
    assert hunts(c, replace(snapshot, owned=snapshot.owned - {19}), nav) == []


def test_at_the_last_place_a_present_is_caught_only_when_its_place_comes_back(monkeypatch):
    c, snapshot, nav = linked()
    c.pc_rated = lambda *args, **kwargs: rate([])
    snapshot = replace(snapshot, party=(*snapshot.party, *[COMMON] * 4), box_counts=(19,) + (20,) * 11)
    for goes in (True, False):
        monkeypatch.setattr('pokesim.pcvalue.Rating.goes_when_full', goes)
        assert bool(hunts(c, snapshot, nav)) is goes


@pytest.mark.parametrize('goes', [True, False])
def test_the_battle_asks_again_whether_the_last_place_of_a_present_comes_back(monkeypatch, goes):
    c, snapshot, nav = linked()
    found, = hunts(c, snapshot, nav)
    c._start(snapshot, nav, found, None, None)
    # The PC fills to its last place while the hunt runs, with nothing in it that may go.
    c.pc_rated = lambda *args, **kwargs: rate([])
    monkeypatch.setattr('pokesim.pcvalue.Rating.goes_when_full', goes)
    met = replace(snapshot, party=(COMMON,) * 6, box_counts=(19,) + (20,) * 11, in_battle=1)
    assert (c.repeat_target(found['species'], found['map'], met, (1,) * 5) == found['species']) is goes
    roomy = replace(met, box_counts=(18,) + (20,) * 11)
    assert c.repeat_target(found['species'], found['map'], roomy, (1,) * 5) == found['species']


def test_a_species_somebody_asks_for_is_no_present():
    c, snapshot, nav = linked()
    c.set_demand({collection.dex(hunts(c, snapshot, nav)[0]['species']): 1}, 5)
    assert not {collection.dex(found['species']) for found in hunts(c, snapshot, nav)} & c.demand().keys()


def test_the_copy_the_catch_leaves_over_is_held_for_two_game_days_and_told_in_the_journal():
    c, snapshot, nav = linked()
    found, = hunts(c, snapshot, nav)
    c._start(snapshot, nav, {**found, 'species': sid(16)}, None, None)
    caught = replace(PIDGEY, level=3, dvs=(4, 2, 3, 4, 5), moves=(33, 0, 0, 0))
    assert c.repeat_target(sid(16), found['map'], replace(snapshot, in_battle=1), caught.dvs) == sid(16)
    after = replace(snapshot, party=(*snapshot.party, caught))
    later(c, after)
    assert c.present['copy'] == identity(asdict(caught)) and c.trade_gives(after) == {c.present['copy']}
    assert [event.title for event in c.take_activity_events()] == ['Caught Pidgey to give to a linked game']
    assert presents.KEY not in c.trade_holds
    c.clock += HELD
    presents.watch(c, after)
    assert c.present['copy'] is None and c.trade_gives(after) == set()


@pytest.mark.parametrize('change', [{}, {'peers': 0}, {'waited': DAY - 1}])
def test_a_copy_the_pc_would_let_go_is_held_instead_of_a_hunt(change):
    from pokesim.pcvalue import may_go
    from pokesim.policies.storage import StorageController
    c, snapshot, nav = linked(**change)
    c.pc_rated = lambda s, extra=(): StorageController.rated(s, None, {}, c, extra=extra)
    best, low = (StoredMon(0, slot, sid(16), level, '', (33, 0, 0, 0), 0, dvs, (0,) * 5, 1)
                 for slot, (level, dvs) in enumerate([(40, (9, 9, 9, 9, 9)), (3, (4, 2, 3, 4, 5))]))
    snapshot = replace(snapshot, party=(COMMON,), stored_details=(best, low),
                       stored_pokemon=tuple((0, mon.species, mon.level, '') for mon in (best, low)))
    going = [row.entry.record for row in c.pc_rated(snapshot) if may_go(row)]
    assert [identity(record) for record in going] == [identity(asdict(low))]
    presents.watch(c, snapshot)
    if change:
        assert c.present['copy'] is None
        return
    assert c.present['copy'] == identity(asdict(low)) and c.trade_gives(snapshot) == {c.present['copy']}
    assert not any(map(may_go, c.pc_rated(snapshot))) and hunts(c, snapshot, nav) == []
    c.clock += HELD
    presents.watch(c, snapshot)
    presents.watch(c, snapshot)
    assert c.present['copy'] is None and any(map(may_go, c.pc_rated(snapshot)))


def test_an_arrival_ends_the_wait_and_an_older_save_starts_it():
    c, snapshot, _ = linked(copy='held')
    c.trade_preferences = lambda: {**ARRIVED, 'another': {'state': FRIEND, 'place': 2}}
    presents.watch(c, snapshot)
    assert c.present == {'newest': 'another', 'since': c.clock, 'tried': None, 'copy': None}
    saved = c.state_dict()
    fresh = Collection()
    fresh.load(saved)
    assert fresh.present == c.present
    del saved['present']
    fresh.load(saved)
    assert fresh.present is None


def test_the_inventory_offers_the_arrival_of_a_full_pc_and_nothing_else(participant, monkeypatch):  # noqa: F811
    emu, *_ = participant
    boxed = lambda position, number, **more: StoredMon(**{**dict(  # noqa: E731
        box=0, position=position, species=sid(number), level=30, nick='', moves=(33,), experience=27000, dvs=(9, 8, 8, 8, 8),
        stat_exp=(0,) * 5, trainer_id=1), **more})
    best, came = boxed(0, 16), boxed(1, 16, level=5, dvs=(3, 2, 3, 4, 5), trainer_id=9)
    held = (best, came)
    policy, snapshot = StrategicPolicy(7), replace(
        done()[1], box_counts=(2,) + (0,) * 11, stored_details=held, party=(COMMON,) * 2,
        stored_pokemon=tuple((mon.box, mon.species, mon.level, mon.nick) for mon in held))
    with emu.store.transaction() as db:
        friends.add(db, friends.name(asdict(came)))
    policy.trade_preferences = lambda: merged(emu.store.trade_preferences())
    emu.policy, emu.snapshot = policy, snapshot
    offered = lambda: [(row['position'], row['present']) for row in runtime_inventory(emu, snapshot)['offers']  # noqa: E731
                       if not row['last_copy']]
    policy.collection.clock, policy.collection.completed_champion = 10 * DAY, True
    presents.watch(policy.collection, snapshot)
    assert offered() == []
    policy.collection.clock += DAY
    assert offered() == [(2, 1)]
    # The mark keeps it from every release, and still lets this trade fetch it.
    monkeypatch.setattr(preparation, 'read_snapshot', lambda *args: snapshot)
    assert preparation.begin(emu, identity(asdict(came)), 'a present')['selected_key'] == identity(asdict(came))


def test_a_silent_coordinator_ends_the_hunt():
    from pokesim.runtime.participant import Participant
    c = Collection()
    owner = SimpleNamespace(emu=SimpleNamespace(policy=SimpleNamespace(collection=c)))
    c.set_demand({}, 5)
    assert Participant.requests_standing(owner)
    c.set_demand({})
    assert not Participant.requests_standing(owner) and not c.peers
