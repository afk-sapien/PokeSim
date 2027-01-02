"""A Pokémon in the Gen II request queue: evolutions stopped and made, the stone kept for it, and what leaves it alone."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim import config
from pokesim.gen2 import (breeding, champion_shop, contest, item_sources, kinds, npc_trades, postgame, quests, release,
                          requests, stones, store_stock, tower, trading, training)
from pokesim.gen2.menus import Remedy
from pokesim.gen2.policy import Goal
from pokesim.gen2.training import identity
from pokesim.planning.queue import QUEUED
from pokesim.trade.preferences import assign, base, stamped, tagged
from tests.game_data import gen2_game
from tests.test_gen2_requests import adventure, evolve, key_of, mon, queue, train

PIDGEY, PIDGEOTTO, ODDISH, GLOOM, VILEPLUME, BELLOSSOM, PIKACHU, RAICHU = 16, 17, 43, 44, 45, 182, 25, 26


@pytest.fixture(params=['gold', 'crystal'])
def data(request):
    return gen2_game(request.param)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, 'EXTRA_STORE_ITEMS', True, raising=False)


@pytest.fixture
def off(monkeypatch):
    monkeypatch.setattr(config, 'EXTRA_STORE_ITEMS', False, raising=False)


def spent(snapshot, *left):
    """The snapshot with every one-time gift used up but the ones named in ``left``."""
    object.__setattr__(snapshot, 'event', lambda name: name not in left)
    return snapshot


def evolving(policy, snapshot, slot, text='What? PIDGEY is evolving!'):
    policy.reads = SimpleNamespace(ui=SimpleNamespace(party_slot=slot))
    screen = SimpleNamespace(party=snapshot.party, stored=snapshot.stored, owned=snapshot.owned, text=text)
    return requests.stop_evolution(policy, screen)


def test_the_evolution_of_the_asked_individual_is_stopped_and_no_other(data):
    asked, other = mon(data, PIDGEY, 18), mon(data, PIDGEY, 18, trainer_id=7)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked, other)
    key = key_of(snapshot, asked)
    # It holds while the request waits behind others too.
    policy.requests = queue(train(key, evolve=False))
    assert policy.requests.running is None
    assert evolving(policy, snapshot, 1).button == 'b'
    assert evolving(policy, snapshot, 2) is None and evolving(policy, snapshot, 0) is None
    assert evolving(policy, snapshot, 1, text='PIDGEY grew to level 18!') is None
    policy.requests = queue(train(key, evolve=True))
    assert evolving(policy, snapshot, 1) is None
    policy.requests = queue()
    assert evolving(policy, snapshot, 1) is None


def test_a_request_evolves_the_exact_individual_into_the_chosen_species_though_it_is_owned(data):
    twin, asked = mon(data, GLOOM, 30, trainer_id=7), mon(data, GLOOM, 30)
    leaf, sun = data.items['LEAF_STONE'], data.items['SUN_STONE']
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), twin, asked, items=((leaf, 1), (sun, 1)))
    snapshot = replace(snapshot, owned=frozenset({ODDISH, GLOOM, VILEPLUME, BELLOSSOM, 157}))
    for into, item in ((VILEPLUME, leaf), (BELLOSSOM, sun)):
        policy.requests = queue(evolve(key_of(snapshot, asked), into, item))
        row = policy.requests.queue.requests[0]
        goal, why = requests._evolve(policy, snapshot, mem, Goal, row)
        project = policy.collection['training']
        assert (goal.key, why) == ('collection_evolve_item', None)
        assert (project['identity'], project['target'], project['item']) == (identity(asked), into, item)
        requests.observe(policy, snapshot)
        assert len(policy.requests) == 1
        grown = replace(asked, species=into)
        requests.observe(policy, replace(snapshot, party=(*snapshot.party[:2], grown)))
        assert len(policy.requests) == 0
        requests.take_back(policy)


def test_an_evolution_that_can_no_longer_be_waits(data):
    asked = mon(data, VILEPLUME, 30)
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), asked)
    policy.requests = queue(evolve(key_of(snapshot, asked), BELLOSSOM, data.items['SUN_STONE']))
    why = requests._evolve(policy, snapshot, mem, Goal, policy.requests.queue.requests[0])[1]
    assert why == 'It can no longer evolve into Bellossom'


def test_the_three_demands_buy_and_keep_the_stone_of_a_request(data, on):
    asked = mon(data, GLOOM, 30)
    leaf, sun = data.items['LEAF_STONE'], data.items['SUN_STONE']
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked)
    snapshot = spent(replace(snapshot, owned=frozenset({ODDISH, GLOOM, VILEPLUME, BELLOSSOM, 182, 192, 157})))
    assert leaf not in store_stock.needs(policy, snapshot) and leaf not in item_sources.item_needs(policy, snapshot)
    policy.requests = queue(evolve(key_of(snapshot, asked), VILEPLUME, leaf))
    assert store_stock.needs(policy, snapshot)[leaf] == 1 and item_sources.item_needs(policy, snapshot)[leaf] == 1
    held = spent(replace(snapshot, items=((leaf, 1),)))
    assert leaf not in store_stock.needs(policy, held) and leaf not in item_sources.item_needs(policy, held)
    assert not contest.needs_sun_stone(policy, snapshot)
    policy.requests = queue(evolve(key_of(snapshot, asked), BELLOSSOM, sun))
    assert contest.needs_sun_stone(policy, snapshot)
    assert not contest.needs_sun_stone(policy, spent(replace(snapshot, items=((sun, 1),))))


def test_the_bots_own_evolutions_leave_the_stone_of_a_request(data):
    asked, own = mon(data, GLOOM, 30), mon(data, GLOOM, 30, trainer_id=7)
    leaf = data.items['LEAF_STONE']
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked, own, items=((leaf, 1),))

    def by_stone():
        return [trainee for *_, trainee, _, item in training.kept_projects(policy, snapshot, 'day') if item == leaf]
    assert by_stone() == [identity(asked), identity(own)]
    policy.requests = queue(evolve(key_of(snapshot, asked), VILEPLUME, leaf))
    assert by_stone() == []
    snapshot = replace(snapshot, items=((leaf, 2),))
    assert by_stone() == [identity(own)]


EEVEE, VAPOREON, JOLTEON = 133, 134, 135


def by_water(data, mon):
    """The bot's own project that makes ``mon`` a Vaporeon."""
    return kinds.project({'identity': identity(mon), 'species': EEVEE, 'target': VAPOREON, 'item': data.items['WATER_STONE'],
                          'terminal': False})


@pytest.fixture
def eevees(data):
    """(policy, snapshot, memory, the queued Eevee, another one). The queued one waits for a Thunder Stone."""
    asked, other = mon(data, EEVEE, 30), mon(data, EEVEE, 30, trainer_id=7)
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), asked, other, items=((data.items['WATER_STONE'], 1),))
    policy.requests = queue(evolve(key_of(snapshot, asked), JOLTEON, data.items['THUNDERSTONE']))
    return policy, snapshot, mem, asked, other


@pytest.mark.parametrize('ask', [lambda key, item: evolve(key, JOLTEON, item), lambda key, item: train(key, evolve=False)])
def test_the_bots_own_evolution_of_a_queued_pokemon_ends_with_its_open_menu(data, eevees, ask):
    policy, snapshot, _, asked, _ = eevees
    policy.requests = queue(ask(key_of(snapshot, asked), data.items['THUNDERSTONE']))
    project = policy.collection['training'] = by_water(data, asked)
    policy.collection['share_holder'] = [1, [2] * 5]
    training.ask(policy, project, Remedy(project['item'], 1, 1))
    requests.observe(policy, snapshot)
    assert not policy.collection['training'] and policy.menu is None and 'share_holder' not in policy.collection


def test_a_save_from_before_the_request_does_not_bring_the_own_evolution_back(data, eevees):
    policy, snapshot, _, asked, _ = eevees
    policy.collection['training'] = by_water(data, asked)
    policy.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    assert policy.collection['training']
    requests.observe(policy, snapshot)
    assert not policy.collection['training']


def test_an_own_evolution_given_back_goes_no_further_once_its_pokemon_is_queued(data, eevees):
    policy, snapshot, mem, asked, other = eevees
    policy.collection.update(training=None, request_aside={'training': by_water(data, asked), 'share_holder': None})
    requests.take_back(policy)
    assert policy.collection['training']['identity'] == identity(asked)
    training.journey(policy, snapshot, mem, Goal, hatch=False)
    assert policy.collection['training']['identity'] == identity(other)


def test_the_bots_work_on_another_copy_of_the_species_goes_on(data, eevees):
    policy, snapshot, mem, _, other = eevees
    project = policy.collection['training'] = by_water(data, other)
    training.ask(policy, project, Remedy(project['item'], 2, 1))
    requests.observe(policy, snapshot)
    assert policy.collection['training'] is project and policy.menu is not None
    policy.menu = None
    assert training.journey(policy, snapshot, mem, Goal, hatch=False).key == 'collection_evolve_item'
    assert policy.collection['training']['identity'] == identity(other)


def test_the_requests_own_training_goes_on(data, eevees):
    policy, snapshot, _, asked, _ = eevees
    row = policy.requests.queue.requests[0]
    requests.install(policy, snapshot, asked, row, target=JOLTEON, item=row.target['item'], terminal=False)
    requests.observe(policy, snapshot)
    assert requests.training(policy) == row.id


def test_no_training_of_the_bot_picks_a_queued_pokemon(data, monkeypatch):
    asked, other = mon(data, 94, 30, moves=(95, 0, 0, 0)), mon(data, 94, 20, trainer_id=7, moves=(95, 0, 0, 0))
    policy, snapshot, mem = adventure(data, mon(data, 157, 100), asked, other)
    monkeypatch.setattr(training, 'site', lambda *args: 'ROUTE_29')
    monkeypatch.setattr(training, 'walk_points', lambda *args: [(5, 5, 0)])
    beasts = [{'species': 244, 'level': 40, 'map': 0}]

    def picks():
        policy.collection['training'] = None
        training.journey(policy, snapshot, mem, Goal, terminal=True, hatch=False)
        activity = postgame.trainee(policy, snapshot)
        return [policy.collection['training']['identity'], quests.roam_lead(policy, snapshot, beasts)[0].trainer_id,
                activity and activity['identity']]
    assert picks() == [identity(asked), asked.trainer_id, identity(asked)]
    policy.requests = queue(train(key_of(snapshot, asked)))
    # Only the best one of a species trains in a turn, and that is the queued one.
    assert picks() == [identity(other), other.trainer_id, None]


def twins(data, first, second):
    """(policy, snapshot, memory) with two copies that only a stamp tells apart, and the listed key of the first."""
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), first, second, items=((data.items['WATER_STONE'], 1),))
    rows = [row.to_dict(egg_view=True) for row in snapshot.party]
    assign(rows)
    return policy, snapshot, mem, rows[1]['trade_key']


def test_a_request_never_ends_or_works_through_a_twin(data):
    eevee, vaporeon = mon(data, EEVEE, 30), mon(data, VAPOREON, 60)
    policy, snapshot, mem, key = twins(data, eevee, vaporeon)
    assert stamped(key)
    policy.requests = queue(evolve(tagged(key), VAPOREON, data.items['WATER_STONE']), train(tagged(key), 50))
    requests.observe(policy, snapshot)
    assert [row.kind for row in policy.requests] == ['evolve', 'train']
    assert [requests.BUILDS[row.kind][1](policy, snapshot, mem, Goal, row) for row in policy.requests] == [
        (None, requests.ALIKE)] * 2
    # Alone again, each goes by its own Pokémon.
    alone = replace(snapshot, party=(snapshot.party[0], vaporeon))
    requests.observe(policy, alone)
    assert len(policy.requests) == 0


def test_the_page_shows_the_level_of_a_queued_pokemon_also_while_its_request_waits(data):
    asked, stone = mon(data, PIDGEY, 40), mon(data, GLOOM, 30)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), asked, stone)
    policy.requests = queue(train(key_of(snapshot, asked)), evolve(key_of(snapshot, stone), VILEPLUME, data.items['LEAF_STONE']))
    requests.observe(policy, snapshot)
    assert policy.requests.running is None and [row.level for row in policy.requests] == [40, 30]
    kept = policy.requests.queue
    requests.observe(policy, snapshot)
    assert policy.requests.queue is kept
    requests.observe(policy, replace(snapshot, party=(snapshot.party[0], replace(asked, level=50), stone)))
    assert [row.level for row in policy.requests] == [30] and policy.requests.queue.ended[0].request.level == 50


def test_a_stone_that_comes_later_says_when_right_after_waiting(data, off, monkeypatch):
    policy, snapshot, mem = adventure(data, mon(data, 157, 80))
    for name in ('pickups', 'phones'):
        monkeypatch.setattr(stones, name, lambda *args: None)
    monkeypatch.setattr(contest, 'journey', lambda *args: None)
    monkeypatch.setattr(store_stock, 'journey', lambda *args: None)
    monkeypatch.setattr(stones, 'missing', lambda *args: None)
    monkeypatch.setattr(store_stock, 'gift_left', lambda *args: False)
    said = [stones.fetch(policy, snapshot, mem, Goal, data.items[name])[1] for name in ('MOON_STONE', 'SUN_STONE', 'LEAF_STONE')]
    assert said == ['The Clefairy dance is on Monday night', 'The Bug-Catching Contest is on Tuesday, Thursday and Saturday',
                    f'No friend has called about the {data.item_names[data.items["LEAF_STONE"]]} yet']


def test_a_stone_says_why_it_can_no_longer_be_had(data, off):
    leaf, moon, sun = (data.items[name] for name in ('LEAF_STONE', 'MOON_STONE', 'SUN_STONE'))
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), mon(data, ODDISH, 20))
    # Crystal's phone friends give Leaf Stones again and again.
    assert stones.missing(policy, spent(snapshot), leaf) == (None if data.game == 'crystal' else stones.NO_SOURCE)
    assert stones.missing(policy, spent(snapshot), moon) is None and stones.missing(policy, spent(snapshot), sun) is None
    gift = 'EVENT_GOT_LEAF_STONE_FROM_BILLS_GRANDPA'
    assert stones.missing(policy, spent(snapshot, gift), leaf) is None
    if data.game == 'gold':
        alone = spent(replace(snapshot, party=snapshot.party[:1]), gift)
        assert stones.missing(policy, alone, leaf) == 'Bill’s grandfather wants to see Oddish first, and none is here'
        assert stones.missing(policy, spent(replace(snapshot, items=((leaf, 1),))), leaf) is None


def test_the_extra_store_items_give_every_stone(data, on):
    policy, snapshot, _ = adventure(data)
    for name in store_stock.STONES:
        assert stones.missing(policy, spent(snapshot), data.items[name]) is None


def test_an_evolution_whose_stone_is_gone_waits_with_the_reason(off):
    data = gen2_game('gold')
    asked = mon(data, GLOOM, 30)
    policy, snapshot, mem = adventure(data, mon(data, 157, 80), asked)
    policy.requests = queue(evolve(key_of(snapshot, asked), VILEPLUME, data.items['LEAF_STONE']))
    row = policy.requests.queue.requests[0]
    assert requests._evolve(policy, spent(snapshot), mem, Goal, row) == (None, stones.NO_SOURCE)
    assert not policy.collection.get('training')


def test_nothing_else_changes_or_gives_away_a_pokemon_in_the_queue(data):
    """Its own request may, and nothing else: no trade, release, Day Care, Tower team or Rare Candy."""
    asked = mon(data, PIDGEY, 50, box=0, position=0)
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), stored=(asked,))
    key = key_of(snapshot, asked)
    row = {**asked.to_dict(egg_view=True), 'trade_key': key, 'trade_preference': 'offered'}
    assert trading._kept(row, set(), policy.requests) == '' and requests.families(policy) == frozenset()
    policy.requests = queue(train(key))
    assert trading._kept(row, set(), policy.requests) == QUEUED
    assert base(key) in release.plan_partners({}, requests.families(policy)) and base(key) in npc_trades.kept(policy)
    assert not release.may_release(policy, snapshot, 0, 0)
    assert requests.queued(policy, asked) and not requests.queued(policy, snapshot.party[0])


def test_no_release_ever_takes_an_egg(data):
    """Not beside better copies in full boxes, not on the owner's request and not by a release already under way. The
    same Pokémon out of its egg may go."""
    from pokesim.gen2.menus import Release
    from pokesim.pcvalue import may_go, releases
    best = mon(data, PIDGEY, 100, box=0, position=0, dvs=(15, 15, 15, 15, 15))
    for egg in (True, False):
        boxed = replace(mon(data, PIDGEY, 5, box=0, position=1, dvs=(3, 3, 5, 6, 7)), egg=egg)
        policy, snapshot, _ = adventure(data, mon(data, 157, 80), stored=(best, boxed))
        snapshot = replace(snapshot, box_counts=(20,) * 14)
        for asked in ({}, {key_of(snapshot, boxed): 'release'}):
            policy.release_requests = lambda asked=asked: asked
            assert release.may_release(policy, snapshot, 0, 1) is not egg
            rated = release.release_rated(policy, snapshot)
            assert [row.entry.record for row in releases(rated, 20)] == ([] if egg else [boxed])
            assert not any(may_go(row) for row in rated if row.entry.egg)
        assert Release(0, 1, [PIDGEY, boxed.trainer_id, list(boxed.dvs)]).giving_up(snapshot) is not egg


def test_a_breeding_pair_never_holds_a_pokemon_in_the_queue(data):
    first = mon(data, 133, 30, box=0, position=0, dvs=(8, 15, 9, 9, 9))
    ditto = mon(data, 132, 30, box=0, position=1, dvs=(3, 3, 5, 6, 7))
    policy, snapshot, _ = adventure(data, mon(data, 157, 80), stored=(first, ditto))
    policy.demand = {133: 1}
    assert breeding.pairings(policy, snapshot)
    policy.requests = queue(train(key_of(snapshot, first)))
    assert not breeding.pairings(policy, snapshot)
    policy.collection['breeding'] = {'target': 133, 'parents': [identity(first), identity(ditto)], 'species': [133, 132],
                                     'duplicate': True}
    breeding.journey(policy, snapshot, Goal)
    assert not policy.collection.get('breeding')


def test_a_tower_team_leaves_out_a_pokemon_in_the_queue():
    data = gen2_game('crystal')
    team = tuple(mon(data, species, 100, trainer_id=index, stats=(300,) * 6, max_hp=300, hp=300)
                 for index, species in enumerate((149, 143, 130, 65)))
    policy, snapshot, _ = adventure(data, *team)
    first = tower.select_team(snapshot)[1]
    policy.requests = queue(train(key_of(snapshot, first[0])))
    kept = tower.select_team(snapshot, kept=lambda row: requests.queued(policy, row))
    assert kept is not None and first[0] not in kept[1]


def test_a_rare_candy_goes_to_another_partner(data):
    asked, other = mon(data, PIDGEY, 90), mon(data, 157, 80)
    policy, snapshot, _ = adventure(data, asked, other)
    assert champion_shop.recipient(data, snapshot, 'RARE_CANDY', champion_shop.queued_slots(policy, snapshot)) == 0
    policy.requests = queue(train(key_of(snapshot, asked)))
    assert champion_shop.recipient(data, snapshot, 'RARE_CANDY', champion_shop.queued_slots(policy, snapshot)) == 1
