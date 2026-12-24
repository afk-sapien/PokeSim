from types import SimpleNamespace

import pytest

from pokesim.gen2 import flash
from pokesim.gen2.menus import FieldMove

DARK, LIT_MAP = 1, 2
DATA = SimpleNamespace(maps={DARK: {'palette': 'PALETTE_DARK'}, LIT_MAP: {'palette': 'PALETTE_AUTO'}})


def mon(*moves, egg=False):
    return SimpleNamespace(species=152, egg=egg, moves=moves)


def policy(allowed=True):
    return SimpleNamespace(data=DATA, flash_map=None, allowed=lambda task, snapshot: allowed)


def snapshot(map_id=DARK, party=(mon(33, 45), mon(33, flash.FLASH)), badges=1, lit=False):
    return SimpleNamespace(map=map_id, party=party, badges=badges, flash=lit)


def test_flash_is_used_once_on_entering_a_dark_map():
    owner = policy()
    assert flash.task(owner, snapshot()) == FieldMove(1, 'FLASH')
    # A refusal or a menu that closed early is not retried on the same map, so the walk goes on dark.
    assert flash.task(owner, snapshot()) is None
    assert flash.task(owner, snapshot(LIT_MAP)) is None
    assert flash.task(owner, snapshot()) == FieldMove(1, 'FLASH')


def test_flash_is_not_used_where_it_is_lit_or_cannot_be_used():
    assert flash.task(policy(), snapshot(LIT_MAP)) is None
    # Flash already lights the cave, for example on a connected floor.
    assert flash.task(policy(), snapshot(lit=True)) is None
    # The game refuses Flash before the Zephyr Badge.
    assert flash.task(policy(), snapshot(badges=0)) is None
    assert flash.task(policy(allowed=False), snapshot()) is None


def test_a_party_without_flash_walks_the_cave_dark():
    assert flash.task(policy(), snapshot(party=(mon(33, 45),))) is None
    assert flash.task(policy(), snapshot(party=(mon(33), mon(flash.FLASH, egg=True)))) is None


def test_dark_maps_come_from_the_map_palette(real_data):
    darks = {real_data.maps[number]['constant'] for number in real_data.maps if flash.dark(real_data, number)}
    assert {'DARK_CAVE_VIOLET_ENTRANCE', 'ROCK_TUNNEL_1F', 'SILVER_CAVE_ROOM_1', 'WHIRL_ISLAND_B1F'} <= darks
    assert not darks & {'VIOLET_CITY', 'SPROUT_TOWER_3F', 'UNION_CAVE_1F', 'SILVER_CAVE_ROOM_2', 'ICE_PATH_1F'}
    # Mount Mortar is dark in Gold and Silver only.
    assert ('MOUNT_MORTAR_1F_OUTSIDE' in darks) == (real_data.game != 'crystal')


def test_flash_is_fetched_after_falkner_only_while_the_road_is_in_violet(real_data):
    from pokesim.gen2.policy import Policy
    owner = Policy(real_data, starter='cyndaquil')
    owner.story_step = lambda snapshot, key, title, row=None: SimpleNamespace(key=key)
    before_story = {'EVENT_GOT_A_POKEMON_FROM_ELM', 'EVENT_GOT_MYSTERY_EGG_FROM_MR_POKEMON', 'EVENT_GAVE_MYSTERY_EGG_TO_ELM'}

    def key(*events):
        state = SimpleNamespace(frame=100, badges=1, party=[], map=real_data.map_ids['VIOLET_CITY'],
                                hall_of_fame_count=0, event=lambda flag: flag in before_story | set(events))
        return owner.story(state, None).key

    assert key() == 'flash'
    assert key('EVENT_GOT_HM05_FLASH') == 'togepi'
    assert owner.completed['flash'] == 100
    # A game already past Violet City never walks back for Flash.
    assert key('EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE') != 'flash'


def test_the_flash_step_reaches_elder_li(real_data):
    from pokesim.story import row
    found = row(2, real_data.game, 'flash')
    assert (found['map'], found['object']) == ('SPROUT_TOWER_3F', 'SageLiScript')


# The hosted champions passed Violet City before the story took Flash there, and the story never walks
# back for it, so every dark cave stayed dark for them. The postgame gifts rung fetches it instead, but only
# for a dark trip: standing in an unlit dark cave, or with the goal under way ending in one.
DARK, LIT, TOWER = 1, 2, 3


def gift_policy(goal=None):
    from pokesim.gen2.policy import Goal
    people = []
    data = SimpleNamespace(game='gold', maps={DARK: {'palette': 'PALETTE_DARK'}, LIT: {'palette': 'PALETTE_AUTO'},
                                              TOWER: {'palette': 'PALETTE_AUTO'}},
                           map_ids={'UNION_CAVE_1F': DARK, 'ROUTE_27': LIT, 'SPROUT_TOWER_3F': TOWER})
    return SimpleNamespace(people=people, monitor_tables={}, clock=0, collection={}, data=data, goal=goal,
                           person=lambda snap, key, label, map_name, script:
                           people.append((key, map_name, script)) or Goal(key, label, map_name, 0, 0))


def champion(*taken, badges=255, map=DARK, flash=False):
    # The party and every box are full, which holds back every Pokémon gift but not an HM.
    flags = {'EVENT_GOT_MASTER_BALL_FROM_ELM', *taken}
    return SimpleNamespace(badges=badges, party=[SimpleNamespace(egg=False)] * 6, box_counts=(20,) * 14, active_box=0,
                           stored=[], pockets={}, event=lambda flag: flag in flags, map=map, flash=flash)


def test_a_champion_in_a_dark_cave_without_hm05_walks_to_elder_li_for_it():
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import gifts
    run = gift_policy()
    assert gifts(run, champion(), Goal).key == 'gift_hm05'
    assert run.people == [('gift_hm05', 'SPROUT_TOWER_3F', 'SageLiScript')]


def test_a_picked_goal_that_ends_in_a_dark_cave_fetches_flash_first():
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import flash_gift
    run = gift_policy()
    assert flash_gift(run, champion(map=LIT), Goal('legend', 'Catch a legend', 'UNION_CAVE_1F', 0, 0)).key == 'gift_hm05'
    assert flash_gift(run, champion(map=LIT), Goal('collection_train', 'Train', 'ROUTE_27', 0, 0)) is None


@pytest.mark.parametrize('before', [None, ('collection_equip', 'NEW_BARK_TOWN'), ('collection_train', 'DARK_CAVE_VIOLET_ENTRANCE')])
@pytest.mark.parametrize('site, key', [('DARK_CAVE_VIOLET_ENTRANCE', 'gift_hm05'), ('ROUTE_27', 'collection_train')])
def test_the_decision_judges_the_goal_it_picks_and_not_the_one_before(data, monkeypatch, before, site, key):
    """The gifts rung read the goal of the step before. A menu that kept its goal hid the training trip into
    a dark cave from it, so the run took one step of the trip and changed its lead before it went for Flash."""
    from test_gen2_less_waiting import clock, expedition, lead, snapshot, stub_activities
    from pokesim.gen2 import quests
    from pokesim.gen2.collection import journey
    from pokesim.gen2.policy import Goal
    real = quests.gifts
    stub_activities(monkeypatch, **{'training.journey': Goal('collection_train', 'Train', site, 5, 5)})
    monkeypatch.setattr(quests, 'gifts', real)
    policy = expedition(data)
    policy.goal = before and Goal(before[0], 'The step before', before[1], 1, 1)
    policy.person = lambda snap, key, label, map_name, script: Goal(key, label, map_name, 0, 0)
    state = snapshot([lead()])
    state.map, state.flash = data.map_ids['ROUTE_27'], False
    # Everything else the gifts rung could offer is taken.
    state.event = lambda flag: flag != 'EVENT_GOT_HM05_FLASH'
    assert journey(policy, state, clock(), Goal).key == key
    # The goal list and the replay capture read the same offers, the late one included.
    assert ('gifts:gift_hm05' in [offer.key for offer in policy.ladder_offers]) == (key == 'gift_hm05')


def test_the_walk_to_elder_li_goes_on_outside_the_cave():
    # Once out of the cave the walk to Sprout Tower is still the goal, so it is not dropped halfway.
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import gifts
    run = gift_policy(Goal('gift_hm05', 'Receive Flash from Elder Li', 'SPROUT_TOWER_3F', 0, 0))
    assert gifts(run, champion(map=LIT), Goal).key == 'gift_hm05'


def test_the_walk_to_elder_li_goes_on_after_a_heal_on_the_way():
    # The heal is the goal while it runs, and the collection's last pick still names the walk it cut into.
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import gifts
    run = gift_policy(Goal('heal', 'Heal', 'ROUTE_27', 0, 0))
    run.ladder_pick = 'gifts:gift_hm05'
    assert gifts(run, champion(map=LIT), Goal).key == 'gift_hm05'
    run.ladder_pick = 'training:collection_train'
    assert gifts(run, champion(map=LIT), Goal) is None


def test_away_from_a_dark_trip_the_flash_gift_waits():
    # Training, gifts and the PC are never cut into for Flash: outside a dark trip the rung offers nothing for it.
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import gifts
    run = gift_policy(Goal('collection_train', 'Train', 'ROUTE_27', 0, 0))
    assert gifts(run, champion(map=LIT), Goal) is None
    # A dark cave Flash already lights needs nothing.
    assert gifts(run, champion(flash=True), Goal) is None
    assert gifts(gift_policy(), champion(map=LIT), Goal) is None
    assert run.people == []


def test_the_flash_gift_needs_the_zephyr_badge_and_is_taken_once():
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import gifts
    run = gift_policy()
    assert gifts(run, champion('EVENT_GOT_HM05_FLASH'), Goal) is None
    # The game refuses Flash outside battle before the Zephyr Badge.
    assert gifts(run, champion(badges=254), Goal) is None
    assert run.people == []


def test_a_flash_gift_that_never_comes_is_set_aside():
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import GIFT_PRESSES, gifts, pressed
    run = gift_policy()
    for _ in range(GIFT_PRESSES - 1):
        pressed(run, 'gift_hm05', 'SPROUT_TOWER_3F')
    assert gifts(run, champion(), Goal).key == 'gift_hm05'
    pressed(run, 'gift_hm05', 'SPROUT_TOWER_3F')
    assert gifts(run, champion(), Goal) is None


def test_the_gifts_rung_waits_for_red(monkeypatch):
    # Gifts are offered only on the collection ladder, which starts once Red is beaten, so a game still on
    # its story road is never pulled back to Violet City for Flash.
    from pokesim.gen2 import collection, kanto
    from pokesim.gen2.policy import Goal
    ladder = []
    monkeypatch.setattr(collection, 'journey', lambda *args: ladder.append(args) or Goal('gift_hm05', 'Flash', 'X', 0, 0))
    unset = {'EVENT_TRAINERS_IN_CERULEAN_GYM', 'EVENT_VIRIDIAN_GYM_BLUE', 'EVENT_RED_IN_MT_SILVER'}
    policy = SimpleNamespace(data=SimpleNamespace(maps={1: {'constant': 'SILVER_CAVE_ROOM_3'}}), collection={},
                             completed={}, story_step=lambda snapshot, key, *args: key)
    snapshot = SimpleNamespace(map=1, badges=65535, frame=100, hall_of_fame_count=1, event=lambda name: name not in unset)
    monkeypatch.setattr(kanto, 'red_funding', lambda *args: None)
    assert kanto.journey(policy, snapshot, SimpleNamespace(byte=lambda name: 10), Goal) == 'red'
    assert ladder == []
    policy.completed['red'] = 100
    monkeypatch.setattr('pokesim.gen2.trips.follow', lambda policy, snapshot, goal: goal)
    assert kanto.journey(policy, snapshot, SimpleNamespace(byte=lambda name: 10), Goal).key == 'gift_hm05'
    assert len(ladder) == 1
