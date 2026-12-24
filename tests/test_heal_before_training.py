"""A team that is ready for a gym once it is whole heals before the gym instead of training (policies/progression.py)."""
from dataclasses import replace

import pytest

from pokesim.planning import boss
from pokesim.policies import strategic
from pokesim.policies.progression import Goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.strategy_data import MAPS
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

    def goal(self, member, here='CINNABAR_ISLAND'):
        self.frame += 60
        s = snap(map=MAPS[here], x=4, y=5, frame=self.frame, badges=self.badges, party=(member,))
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
    # The trip holds inside the Center until the nurse is done.
    assert walk.goal(member, 'CINNABAR_POKECENTER') == 'heal'
    assert walk.goal(WHOLE, 'CINNABAR_POKECENTER') == 'volcano'


def test_with_no_nurse_in_reach_the_hurt_team_trains(monkeypatch):
    assert Walk(monkeypatch, nurse=False).goal(HURT) == 'train_volcano'


@pytest.mark.parametrize('story', (CHALLENGE, DOORS))
def test_a_team_hurt_again_on_every_walk_goes_in_once_its_trips_are_spent(monkeypatch, story):
    walk = Walk(monkeypatch, story)
    for _ in range(boss.TRIPS):
        assert walk.goal(HURT) == 'heal'
        assert walk.goal(HURT, 'CINNABAR_POKECENTER') == 'heal'
        assert walk.goal(WHOLE, 'CINNABAR_POKECENTER') == 'volcano'
        assert walk.goal(WHOLE) == 'volcano'
    for lost in range(3):
        assert walk.goal(replace(HURT, hp=HURT.hp - lost)) == 'volcano'


def test_spent_trips_answer_for_the_nurse_without_a_map_search(monkeypatch):
    walk = Walk(monkeypatch)
    for _ in range(boss.TRIPS):
        assert walk.goal(HURT) == 'heal'
        assert walk.goal(WHOLE, 'CINNABAR_POKECENTER') == 'volcano'
    monkeypatch.setattr(walk.policy, '_nurse_in_reach', lambda s: pytest.fail('searched'))
    for lost in range(3):
        assert walk.goal(replace(HURT, hp=HURT.hp - lost)) == 'volcano'


def test_a_side_goal_gives_the_hurt_team_no_new_trips(monkeypatch):
    walk = Walk(monkeypatch)
    for _ in range(boss.TRIPS):
        assert walk.goal(HURT) == 'heal'
        assert walk.goal(WHOLE, 'CINNABAR_POKECENTER') == 'volcano'
    assert walk.goal(HURT) == 'volcano'
    monkeypatch.setattr(strategic, 'story_goal', lambda *args: Goal('hm_fly', 'Fetch HM02', 'Fly saves walks'))
    assert walk.goal(HURT) == 'hm_fly'
    monkeypatch.setattr(strategic, 'story_goal', lambda *args: CHALLENGE)
    assert walk.goal(HURT) == 'volcano'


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
    whole = replace(WHOLE, level=60, attack=110, defense=110, speed=110, special=110, hp=170, max_hp=170)
    walk = Walk(monkeypatch, league, badges=255)
    assert walk.goal(replace(whole, hp=100), 'VIRIDIAN_CITY') == 'train_league'


def test_the_journal_names_the_leader_and_the_reason(monkeypatch):
    walk = Walk(monkeypatch, DOORS)
    for member, here in ((HURT, 'CINNABAR_ISLAND'), (WHOLE, 'CINNABAR_POKECENTER')):
        walk.goal(member, here)
    row, = (row for row in walk.policy.collection.activity_events if row['title'].startswith('Healed before'))
    assert row['title'] == 'Healed before Blaine'
    assert row['body'] == 'The party was too hurt or low on strong PP for this battle, so it healed at a Pokémon Center first.'
