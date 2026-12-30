"""A person's hunt in Gen II: which place, which wild copy counts, how it is caught and when it is done."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, kinds, ledger, places, release, requests
from pokesim.gen2.policy import Goal
from pokesim.gen2.standdown import stand_down
from pokesim.runtime.requests import Requests
from pokesim.store import Store
from pokesim.trade.preferences import KEEP
from tests.game_data import gen2_game
from tests.test_gen2_battle_start import Cartridge
from tests.test_gen2_requests import adventure, hunt, key_of, mon, queue

PLAIN, TWO_STARS, FOUR_STARS = (5, 4, 3, 2, 1), (8, 12, 12, 10, 12), (15,) * 5
NIGHT = 2


@pytest.fixture
def gold():
    return gen2_game('gold')


def meet(policy, snapshot, species=16, dvs=PLAIN, transformed=False, **fields):
    """The snapshot of a wild battle with a foe of ``dvs``."""
    policy.reads = SimpleNamespace(
        enemy=SimpleNamespace(species=species, dvs=dvs, transformed=transformed, status=0, moves=(33, 0, 0, 0), shown_dvs=dvs),
        battle=SimpleNamespace(from_script=False))
    return replace(snapshot, **{'in_battle': 1, 'enemy_species': species, 'enemy_level': 5, 'enemy_hp': 20, 'enemy_max_hp': 20,
                                **fields})


def hunting(data, row, *party, **fields):
    """An adventure whose hunt ``row`` runs."""
    policy, snapshot, mem = adventure(data, *party, rows=[row], **fields)
    policy.requests.run(row['id'])
    policy.collection['request'] = kinds.request({
        'kind': 'request.hunt', 'request': row['id'], 'species': row['target']['species'], 'suspended': False,
        'spot': f'grass:{snapshot.map}', 'row': {'map': snapshot.map, 'method': 'grass', 'species': 16, 'chance': 1, 'time': 'any'}})
    return policy, snapshot, mem


def caught(policy, battle):
    species = policy.wild_species(battle)
    return policy._judge_catch(battle, species, False, policy.wild_shiny(battle), False, requests.match(policy, battle))


@pytest.mark.parametrize('success, dvs, shiny, expected', [
    ('any', PLAIN, False, requests.ANY), ('any', FOUR_STARS, False, requests.ANY),
    ('shiny', FOUR_STARS, False, None), ('shiny', PLAIN, True, requests.HELD),
    (2, PLAIN, False, None), (2, TWO_STARS, False, requests.HELD), (2, FOUR_STARS, False, requests.HELD),
    (4, TWO_STARS, False, None), (4, FOUR_STARS, False, requests.HELD)])
def test_a_wild_copy_counts_by_what_the_person_asked_for(gold, success, dvs, shiny, expected):
    row = hunt(success=success) if isinstance(success, str) else hunt(success='dvs', rating=success)
    policy, snapshot, _ = hunting(gold, row)
    battle = meet(policy, snapshot, dvs=dvs, enemy_shiny=shiny)
    assert requests.match(policy, battle) == expected
    # Pidgey is owned, so nothing else wants a plain copy.
    assert caught(policy, battle) == (expected is not None)


def test_no_other_battle_counts(gold):
    policy, snapshot, _ = hunting(gold, hunt())
    assert requests.match(policy, meet(policy, snapshot, species=19)) is None
    assert requests.match(policy, meet(policy, snapshot, in_battle=2)) is None
    assert requests.match(policy, meet(policy, snapshot, bug_contest=True)) is None
    # A Ditto that looks like a Pidgey is caught as a Ditto.
    assert requests.match(policy, meet(policy, snapshot, transformed=True)) is None
    policy.requests.run(None)
    assert requests.match(policy, meet(policy, snapshot)) is None


def test_a_missing_species_and_a_shiny_are_still_caught_and_leave_the_hunt_running(gold):
    policy, snapshot, _ = hunting(gold, hunt(success='dvs', rating=4))
    for battle in (meet(policy, snapshot, species=19), meet(policy, snapshot, enemy_shiny=True)):
        meet(policy, snapshot, species=battle.enemy_species)
        assert requests.match(policy, battle) is None and caught(policy, battle)
    assert len(policy.requests) == 1


def test_a_rating_match_is_held_to_the_end_like_a_shiny(gold, monkeypatch):
    # With the ball floor reached and no room rule open, only a held copy is thrown at.
    monkeypatch.setattr(ledger, 'spare_throw', lambda *args: False)
    monkeypatch.setattr(release, 'reserve_allows', lambda *args: False)
    policy, snapshot, _ = hunting(gold, hunt(success='dvs', rating=2))
    assert caught(policy, meet(policy, snapshot, dvs=TWO_STARS))
    assert not caught(policy, meet(policy, snapshot, dvs=PLAIN))
    plain, there, _ = hunting(gold, hunt())
    assert not caught(plain, meet(plain, there))


@pytest.mark.parametrize('held, wanted, leaves', [(True, False, False), (False, True, False), (False, False, True)])
def test_a_hunted_foe_is_never_left_for_long_odds(gold, held, wanted, leaves, monkeypatch):
    from pokesim.gen2.policy import battle as module
    policy, snapshot, _ = adventure(gold)
    monkeypatch.setattr(module, 'match', lambda policy, snapshot: requests.ANY if wanted else None)
    policy._weakener = lambda *args: None
    policy.long_odds = lambda *args, **kwargs: module.LEAVE
    turn = SimpleNamespace(catch=True, leaves=False, trapped=False, weaken=None, partner=False, held=held, species=16,
                           can_escape=True)
    assert (policy._catch_switch(snapshot, turn, 0) is module.LEAVE) == leaves


def test_each_wild_pokemon_of_the_species_is_counted_once(gold):
    policy, snapshot, _ = hunting(gold, hunt(success='shiny'))
    for _ in range(3):
        requests.observe(policy, meet(policy, snapshot))
    assert policy.requests.active.seen == 1
    requests.observe(policy, snapshot)
    requests.observe(policy, meet(policy, snapshot, species=19))
    assert policy.requests.active.seen == 1
    requests.observe(policy, snapshot)
    requests.observe(policy, meet(policy, snapshot))
    assert policy.requests.active.seen == 2


@pytest.mark.parametrize('boxed', [False, True])
def test_the_hunt_is_done_once_the_match_is_held_and_its_copy_is_locked(gold, tmp_path, boxed):
    store = Store(tmp_path)
    # A twin caught before does not end the hunt.
    old = mon(gold, 16, 5, dvs=TWO_STARS, trainer_id=100)
    policy, snapshot, _ = hunting(gold, hunt(success='dvs', rating=2), mon(gold, 157, 80), old)
    policy.requests, asked = Requests(store), policy.requests
    policy.requests.restore(asked.queue.to_dict())
    policy.requests.run('a')
    requests.observe(policy, meet(policy, snapshot, dvs=TWO_STARS))
    requests.observe(policy, snapshot)
    assert len(policy.requests) == 1
    new = replace(old, level=7, experience=343, **({'box': 0, 'position': 0} if boxed else {}))
    after = replace(snapshot, stored=(new,)) if boxed else replace(snapshot, party=(*snapshot.party, new))
    requests.observe(policy, meet(policy, snapshot, dvs=TWO_STARS))
    requests.observe(policy, after)
    assert len(policy.requests) == 0 and policy.requests.queue.ended[0].how == 'done'
    assert store.trade_preferences()[key_of(after, new)]['state'] == KEEP
    store.close()


def test_a_copy_that_got_away_or_was_no_match_leaves_the_hunt_running(gold):
    policy, snapshot, _ = hunting(gold, hunt(success='dvs', rating=2), mon(gold, 157, 80))
    requests.observe(policy, meet(policy, snapshot, dvs=TWO_STARS))
    requests.observe(policy, snapshot)
    requests.observe(policy, meet(policy, snapshot, dvs=PLAIN))
    requests.observe(policy, replace(snapshot, party=(*snapshot.party, mon(gold, 16, 5, dvs=PLAIN))))
    assert len(policy.requests) == 1


def reload(policy):
    """Load the save of this moment, as a restart does."""
    policy.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    policy.requests.loaded(None)
    assert policy.requests.running is None


@pytest.mark.parametrize('met, detour', [(True, False), (True, True), (False, False)])
def test_a_load_inside_the_battle_still_knows_the_wanted_foe(gold, met, detour):
    policy, snapshot, _ = hunting(gold, hunt(success='dvs', rating=4), mon(gold, 157, 80))
    # On a detour to heal or shop the hunt is set aside and still runs.
    policy.collection['request']['suspended'] = detour
    battle = meet(policy, snapshot, dvs=FOUR_STARS)
    if met:
        requests.observe(policy, battle)
    reload(policy)
    requests.observe(policy, battle)
    assert requests.match(policy, battle) == requests.HELD and caught(policy, battle)
    assert next(iter(policy.requests)).seen == 1
    # A second load, right after the catch.
    reload(policy)
    requests.observe(policy, replace(snapshot, party=(*snapshot.party, mon(gold, 16, 5, dvs=FOUR_STARS))))
    assert [row.how for row in policy.requests.queue.ended] == ['done']


def test_a_load_takes_up_no_hunt_that_waited_or_left_the_queue(gold):
    policy, snapshot, _ = hunting(gold, hunt())
    policy.collection['request']['suspended'] = True
    reload(policy)
    battle = meet(policy, snapshot)
    requests.observe(policy, battle)
    assert policy.requests.running is None and requests.match(policy, battle) is None
    policy.collection['request']['suspended'] = False
    policy.requests.edit({'op': 'cancel', 'id': 'a'})
    policy.requests.edit({'op': 'add', 'request': hunt('b')})
    requests.observe(policy, battle)
    assert policy.requests.running is None


@pytest.mark.parametrize('boxed', [False, True])
def test_a_catch_on_the_last_allowed_encounter_is_done_and_locked(gold, tmp_path, boxed):
    from pokesim.runtime.game_loop import GameLoop
    store = Store(tmp_path)
    policy, snapshot, _ = hunting(gold, {**hunt(), 'encounters': 1}, mon(gold, 157, 80))
    policy.requests, asked = Requests(store), policy.requests
    policy.requests.restore(asked.queue.to_dict())
    policy.requests.run('a')
    policy.step = lambda ctx: requests.observe(policy, ctx.snapshot) or []
    clock = iter(range(0, 6000, 60))
    decider = SimpleNamespace(clock=lambda: next(clock), ask=lambda policy, snapshot, pb: policy.step(
        SimpleNamespace(snapshot=snapshot)))
    loop = GameLoop(SimpleNamespace(pb=None, policy=policy, frame=0), decider, None)
    battle = meet(policy, snapshot)
    loop.decide(snapshot)
    loop.decide(battle)
    loop.decide(battle)
    assert policy.requests.active.out
    new = mon(gold, 16, 5, dvs=PLAIN, **({'box': 0, 'position': 0} if boxed else {}))
    after = replace(snapshot, stored=(new,)) if boxed else replace(snapshot, party=(*snapshot.party, new))
    # The ball puts the copy away before the battle is over.
    loop.decide(replace(battle, party=after.party, stored=after.stored))
    assert len(policy.requests) == 1
    loop.decide(after)
    assert [row.how for row in policy.requests.queue.ended] == ['done']
    assert store.trade_preferences()[key_of(after, new)]['state'] == KEEP
    store.close()


def build(policy, snapshot, mem):
    return requests._hunt(policy, snapshot, mem, Goal, next(iter(policy.requests)))


@pytest.fixture
def reachable(monkeypatch):
    """Every place is one walk away and shows something to search."""
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [(30, 9, None)])
    monkeypatch.setattr(places, 'closed', lambda policy, snapshot, place: None)


def test_a_hunt_walks_the_row_of_its_place_and_names_its_request(gold):
    policy, snapshot, mem = adventure(gold, rows=[hunt(place=f'grass:{gold.map_ids["ROUTE_30"]}')], x=30, y=8)
    goal, why = build(policy, snapshot, mem)
    record = policy.collection['request']
    assert why is None and goal.key == 'collection_hunt' and goal.map_name == 'ROUTE_30' and goal.label.startswith('Hunt 16')
    assert record['spot'] == f'grass:{gold.map_ids["ROUTE_30"]}' and not record['suspended']
    assert kinds.running(policy.collection) == (kinds.REQUEST_HUNT, record)


@pytest.mark.parametrize('success, expected', [('any', 1), ('shiny', 2)])
def test_the_best_place_for_a_shiny_is_where_the_species_is_common_and_not_the_nearest(gold, monkeypatch, success, expected):
    policy, snapshot, _ = adventure(gold)
    near, far = (places.Place(ident, 'grass', False, 5, dict.fromkeys(places.TIMES, chance)) for ident, chance in ((1, 20), (2, 40)))
    monkeypatch.setattr(places, 'places', lambda policy, species: [near, far])
    monkeypatch.setattr(places, 'closed', lambda *args: None)
    monkeypatch.setattr(places, 'travel', lambda policy, snapshot, place: 0 if place is near else 60000)
    target = {'species': 16, 'success': success, 'rating': None}
    assert places.best(policy, snapshot, target, 'day', None, lambda place: False)[0].map == expected


def test_a_running_hunt_keeps_its_place_and_a_stuck_one_moves_on(gold, reachable):
    policy, snapshot, mem = adventure(gold, rows=[hunt()])
    build(policy, snapshot, mem)
    first = policy.collection['request']['spot']
    policy.requests.run('a')
    far = replace(snapshot, map=gold.map_ids['ROUTE_2'])
    build(policy, far, mem)
    assert policy.collection['request']['spot'] == first
    # Taken up again after a wait it looks for the best place anew.
    policy.requests.run(None)
    build(policy, far, mem)
    second = policy.collection['request']['spot']
    assert second != first
    policy.requests.run('a')
    assert requests.end_place(policy)
    build(policy, far, mem)
    assert policy.collection['request']['spot'] != second
    # A chosen place is never swapped for another.
    policy.requests = queue(hunt(place=first))
    stand_down(policy, requests.place_key('a', first))
    assert build(policy, snapshot, mem) == (None, requests.STUCK)


def test_a_species_of_another_time_of_day_waits_and_says_when(gold, reachable):
    policy, snapshot, mem = adventure(gold, rows=[hunt(species=163)], time=1)
    assert build(policy, snapshot, mem) == (None, 'It appears only at night')
    assert not policy.collection.get('request')
    policy, snapshot, mem = adventure(gold, rows=[hunt(species=163)], time=NIGHT)
    assert build(policy, snapshot, mem)[1] is None


def test_a_hunt_does_not_judge_the_map_it_stands_on_while_that_loads(gold, monkeypatch):
    monkeypatch.setattr(collection, 'encounter_points', lambda *args, **kwargs: [])
    policy, snapshot, mem = hunting(gold, hunt())
    build(policy, snapshot, mem)
    assert policy.collection['request']['spot'] == f'grass:{snapshot.map}'


def test_a_full_pc_waits_and_a_full_active_box_is_emptied_first(gold, reachable):
    policy, snapshot, mem = adventure(gold, rows=[hunt()])
    # The last place alone lets no catch in while nothing may go.
    sealed = replace(snapshot, party=snapshot.party * 6, box_counts=(19,) + (20,) * 13)
    assert build(policy, sealed, mem) == (None, requests.NO_ROOM)
    full = replace(snapshot, party=snapshot.party * 6, box_counts=(20,) + (0,) * 13)
    goal, why = build(policy, full, mem)
    assert (goal.key, why) == ('collection_box', None)


def test_a_shiny_hunt_a_person_asked_for_runs_at_the_last_place(gold, reachable):
    policy, snapshot, mem = adventure(gold, rows=[hunt(success='shiny')])
    sealed = replace(snapshot, party=snapshot.party * 6, box_counts=(19,) + (20,) * 13)
    assert build(policy, sealed, mem)[1] is None
    assert build(policy, replace(sealed, box_counts=(20,) * 14), mem) == (None, requests.NO_ROOM)


def unown(data, unlocked, success='any', rating=None):
    policy, snapshot, mem = adventure(data, rows=[hunt(species=201, success=success, rating=rating)])
    policy.memory = Cartridge(data, wTimeOfDay=1, wUnlockedUnowns=unlocked)
    return places.blocked(policy, 201), lambda: build(policy, snapshot, mem)


def test_an_unown_is_shiny_only_as_i_or_v_and_four_stars_only_as_z(gold, reachable):
    # Bit 0 lets A to K appear, bit 1 L to R, bit 2 S to W and bit 3 X to Z.
    assert set(unown(gold, 0)[0]) == set(places.ODDS)
    assert set(unown(gold, 0b0001)[0]) == {'dvs4'}
    assert set(unown(gold, 0b0010)[0]) == {'shiny', 'dvs4'}
    assert set(unown(gold, 0b0100)[0]) == {'dvs4'}
    assert unown(gold, 0b1100)[0] == {}
    assert set(unown(gold, 0b1000)[0]) == {'shiny'}
    blocked, ask = unown(gold, 0b0010, 'shiny')
    assert ask() == (None, blocked['shiny'])
    assert unown(gold, 0b0010)[1]()[1] is None


def test_the_dv_facts_behind_the_unown_rule():
    from pokecore.gen1_battle_power import dv_rating
    from pokesim.gen2.collection import unown_letter
    # The two DV bytes of a shiny: any of these attacks over a defense, speed and special of 10.
    shinies = {unown_letter((attack << 4 | 10, 0xAA)) for attack in (2, 3, 6, 7, 10, 11, 14, 15)}
    assert shinies == {places.LETTER_I, places.LETTER_V}
    assert unown_letter((0xFF, 0xFF)) == places.LETTER_Z
    for stars, dvs in places.STARS.items():
        assert dv_rating({'dvs': dvs})['dv_stars'] == stars
        assert places.ODDS[f'dvs{stars}'] < places.ODDS.get(f'dvs{stars - 1}', 1)
