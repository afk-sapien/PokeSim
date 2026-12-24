"""A team that is ready for a gym once it is whole heals before the gym instead of training (policies/progression.py)."""
from dataclasses import replace

import pytest

from pokesim.planning import boss
from pokesim.policies import strategic
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.strategy_data import ITEMS, MAPS
from shortcut_fakes import Recorder
from test_events import snap
from test_strategy import mon

SURF, CENTER = 57, MAPS['CINNABAR_POKECENTER']
# Against Blaine this Lv 40 scores 81 when whole and 73 at 90% of its HP, and 75 is enough.
WHOLE = mon(species=177, level=40, types=(21, 21), moves=(SURF, 0, 0, 0), pp=(15, 0, 0, 0), max_pp=(15, 0, 0, 0),
            hp=120, max_hp=120, attack=60, defense=60, speed=60, special=60)
HURT = replace(WHOLE, hp=108)
WEAK = replace(WHOLE, level=36, hp=108, max_hp=108)
CHALLENGE = Goal('volcano', 'Challenge Blaine', 'Win the seventh badge')
DOORS = Goal('volcano', "Open Blaine's gym doors", 'Get past the quiz')


class Walk:
    """One policy on the way to a gym or the League, stepped with the party and place each step names."""

    def __init__(self, monkeypatch, story=CHALLENGE, nurse=True, badges=63):
        self.policy, self.frame, self.badges = StrategicPolicy(1), 1000, badges
        monkeypatch.setattr(strategic, 'story_goal', lambda *args: story)
        self.policy.nav.distance_lookup = lambda *args, **kwargs: lambda targets: 12 if nurse else None
        Recorder.on(self.policy)

    def goal(self, member, here='CINNABAR_ISLAND', items=()):
        self.frame += 60
        s = snap(map=MAPS[here], x=4, y=5, frame=self.frame, badges=self.badges, party=(member,), items=items)
        self.policy.observed_map = s.map
        # The walk the step before started is over by now.
        self.policy.shortcut.cancel()
        self.policy.step(PolicyContext(s, 0, self.policy.mem))
        assert self.policy.pick is not None, 'the step ended before it chose a goal'
        return self.policy.goal.key


@pytest.mark.parametrize('story', (CHALLENGE, DOORS))
@pytest.mark.parametrize('member', (HURT, replace(WHOLE, status=8), replace(WHOLE, pp=(0, 0, 0, 0))))
def test_a_team_only_its_wounds_hold_back_heals_and_then_takes_on_the_gym(monkeypatch, story, member):
    walk = Walk(monkeypatch, story)
    assert walk.goal(member) == 'heal'
    # The gym stays the plan behind the heal. An ordinary heal can also start with training behind it.
    assert walk.policy.pick.key == 'volcano'
    # The trip holds inside the Center until the nurse is done.
    assert walk.goal(member, 'CINNABAR_POKECENTER') == 'heal'
    assert walk.goal(WHOLE, 'CINNABAR_POKECENTER') == 'volcano'


def test_with_no_nurse_in_reach_the_hurt_team_trains(monkeypatch):
    assert Walk(monkeypatch, nurse=False).goal(HURT) == 'train_volcano'


def spend(walk, member=HURT):
    """Take every heal trip before the gym, each one ended by the nurse."""
    for _ in range(boss.TRIPS):
        assert walk.goal(member) == 'heal'
        assert walk.goal(member, 'CINNABAR_POKECENTER') == 'heal'
        assert walk.goal(WHOLE, 'CINNABAR_POKECENTER') == 'volcano'
        assert walk.goal(WHOLE) == 'volcano'


@pytest.mark.parametrize('story', (CHALLENGE, DOORS))
def test_a_team_hurt_again_on_every_walk_trains_once_its_trips_are_spent(monkeypatch, story):
    walk = Walk(monkeypatch, story)
    spend(walk)
    # The trips answer without a search of the map.
    monkeypatch.setattr(walk.policy, '_nurse_in_reach', lambda s: pytest.fail('searched'))
    for lost in range(3):
        assert walk.goal(replace(HURT, hp=HURT.hp - lost)) == 'train_volcano'


def test_a_side_goal_gives_the_hurt_team_no_new_trips(monkeypatch):
    walk = Walk(monkeypatch)
    spend(walk)
    assert walk.goal(HURT) == 'train_volcano'
    monkeypatch.setattr(strategic, 'story_goal', lambda *args: Goal('hm_fly', 'Fetch HM02', 'Fly saves walks'))
    assert walk.goal(HURT) == 'hm_fly'
    monkeypatch.setattr(strategic, 'story_goal', lambda *args: CHALLENGE)
    assert walk.goal(HURT) == 'train_volcano'


def test_training_while_the_way_to_the_nurse_is_shut_gives_no_new_trips(monkeypatch):
    walk = Walk(monkeypatch)
    for trip in range(1, boss.TRIPS + 1):
        monkeypatch.setattr(walk.policy, '_nurse_in_reach', lambda s: False)
        assert walk.goal(HURT) == 'train_volcano'
        monkeypatch.setattr(walk.policy, '_nurse_in_reach', lambda s: True)
        # The way opens on another map, where the search is made again.
        assert walk.goal(HURT, 'POKEMON_MANSION_1F') == 'heal'
        assert walk.policy.boss_gate.trips == trip
        assert walk.goal(WHOLE) == 'volcano'
    assert walk.goal(HURT, 'POKEMON_MANSION_1F') == 'train_volcano'


def test_a_failed_search_for_the_nurse_is_kept_until_the_map_changes(monkeypatch):
    walk, searched = Walk(monkeypatch), []
    monkeypatch.setattr(walk.policy, '_nurse_in_reach', lambda s: searched.append(s.map))
    for here in ('CINNABAR_ISLAND', 'POKEMON_MANSION_1F'):
        for lost in range(4):
            assert walk.goal(replace(HURT, hp=HURT.hp - lost), here) == 'train_volcano'
    assert searched == [MAPS['CINNABAR_ISLAND'], MAPS['POKEMON_MANSION_1F']]


def test_a_status_the_bag_cures_takes_no_trip(monkeypatch):
    walk, poisoned = Walk(monkeypatch), replace(WHOLE, status=8, pp=(14, 0, 0, 0))
    for _ in range(boss.TRIPS):
        assert walk.goal(poisoned, items=((ITEMS['ANTIDOTE'], 1),)) != 'heal'
        assert walk.policy.boss_gate.trips == 0
        assert walk.goal(replace(poisoned, status=0)) == 'volcano'
    assert not [row for row in walk.policy.collection.activity_events if row['title'].startswith('Healed before')]
    # Every trip is still there for a wound only the nurse mends.
    spend(walk)


def test_inside_the_gym_the_hurt_team_carries_on(monkeypatch):
    # The matchup rule never judged a team inside the gym, so only the half rule turns it back there.
    assert Walk(monkeypatch).goal(HURT, 'CINNABAR_GYM') == 'volcano'


def test_a_team_too_weak_when_whole_still_trains(monkeypatch):
    assert Walk(monkeypatch).goal(WEAK) == 'train_volcano'
    assert Walk(monkeypatch).goal(replace(WEAK, hp=90)) == 'train_volcano'


def test_the_level_a_loss_asks_for_is_not_healed_away(monkeypatch):
    walk = Walk(monkeypatch)
    walk.policy.losses.note('volcano', WHOLE.level)
    assert walk.goal(HURT) == 'train_volcano'


def test_the_league_still_trains_a_hurt_team(monkeypatch):
    league = Goal('league_entrance', 'Challenge the Pokémon League', 'Become the Champion')
    whole = replace(WHOLE, level=60, attack=110, defense=110, speed=110, special=180, hp=170, max_hp=170)
    walk = Walk(monkeypatch, league, badges=255)
    # Whole it is ready, so only the wounds send it to train.
    assert walk.goal(whole, 'VIRIDIAN_CITY') == 'league_entrance'
    assert walk.goal(replace(whole, hp=100), 'VIRIDIAN_CITY') == 'train_league'


# This one beats the Tower ghost's 80 HP by a little when whole, and falls first at 91 HP.
FUJI = Goal('fuji', 'Rescue Mr. Fuji', 'Win the Poké Flute')
CLIMBER = mon(level=47, types=(0, 0), moves=(33, 0, 0, 0), pp=(35, 0, 0, 0), max_pp=(35, 0, 0, 0),
              hp=119, max_hp=119, attack=140, defense=30)
CLIMBED = replace(CLIMBER, hp=91)
SCOPE = ((ITEMS['SILPH_SCOPE'], 1),)


class Tower(Walk):
    def __init__(self, monkeypatch, nurse=True):
        super().__init__(monkeypatch, FUJI, nurse, badges=15)

    def goal(self, member, here='LAVENDER_TOWN', items=SCOPE):
        return super().goal(member, here, items)


@pytest.mark.parametrize('here', ('LAVENDER_TOWN', 'POKEMON_TOWER_5F'))
def test_a_fighter_too_hurt_for_the_tower_ghost_heals_first(monkeypatch, here):
    walk = Tower(monkeypatch)
    assert walk.goal(CLIMBED, here) == 'heal'
    assert walk.goal(CLIMBED, 'LAVENDER_POKECENTER') == 'heal'
    assert walk.goal(CLIMBER, 'LAVENDER_POKECENTER') == 'fuji'
    assert walk.goal(CLIMBER, here) == 'fuji'
    row, = (row for row in walk.policy.collection.activity_events if row['title'].startswith('Healed before'))
    assert row['title'] == 'Healed before the ghost in Pokémon Tower'


def test_the_tower_ghost_is_met_hurt_once_the_trips_are_spent(monkeypatch):
    walk = Tower(monkeypatch)
    for _ in range(boss.TRIPS):
        assert walk.goal(CLIMBED) == 'heal'
        assert walk.goal(CLIMBER, 'LAVENDER_POKECENTER') == 'fuji'
        assert walk.goal(CLIMBER) == 'fuji'
    assert walk.goal(CLIMBED) == 'fuji'


def test_no_heal_trip_for_a_ghost_that_is_beaten_or_not_yet_seen_through(monkeypatch):
    assert Tower(monkeypatch).goal(CLIMBED, items=()) == 'fuji'
    walk = Tower(monkeypatch)
    monkeypatch.setattr(strategic, 'ghost_waits', lambda s: False)
    assert walk.goal(CLIMBED) == 'fuji'


def test_a_scratch_takes_no_trip_before_the_tower_ghost(monkeypatch):
    assert Tower(monkeypatch).goal(replace(CLIMBER, hp=112)) == 'fuji'


@pytest.mark.parametrize('worn', (dict(hp=50), dict(status=2), dict(pp=(0, 0, 0, 0))))
def test_a_fighter_too_weak_for_the_tower_ghost_goes_in_whole(monkeypatch, worn):
    weak = replace(CLIMBER, hp=60, max_hp=60)
    assert Tower(monkeypatch).goal(weak) == 'fuji'
    assert Tower(monkeypatch).goal(replace(weak, **worn)) == 'heal'


def test_the_journal_names_the_leader_and_the_reason(monkeypatch):
    walk = Walk(monkeypatch, DOORS)
    for member, here in ((HURT, 'CINNABAR_ISLAND'), (WHOLE, 'CINNABAR_POKECENTER')):
        walk.goal(member, here)
    row, = (row for row in walk.policy.collection.activity_events if row['title'].startswith('Healed before'))
    assert row['title'] == 'Healed before Blaine'
    assert row['body'] == 'The party was too hurt or low on strong PP for this battle, so it healed at a Pokémon Center first.'
