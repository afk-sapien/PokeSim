"""A wild Pokémon caught on the walk to the Battle Tower neither turns the walk to a nurse nor to a PC."""
from dataclasses import replace

import pytest

from pokesim.gen2.teams import key
from tests.game_data import gen2_game
from tests.test_gen2_field_cure import policy_with_center, snapshot

ASLEEP = 2


@pytest.fixture
def walk(monkeypatch):
    """The policy and the view of a healthy team on its way to Olivine."""
    crystal = gen2_game('crystal')
    policy = policy_with_center(crystal, monkeypatch)
    policy.memory = None
    view = snapshot(crystal, 'ROUTE_34', [], status=0)
    # The shared helper gives four DVs, and a Pokémon has a key only with five.
    view = replace(view, party=tuple(replace(mon, dvs=(1, 2, 3, 4, 5)) for mon in view.party))
    policy.collection['tower'] = {'team': [], 'original': [key(mon) for mon in view.party], 'cap': 50, 'entered': False,
                                  'returning': False, 'trained': True}
    return policy, view


def travel(policy, view):
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.tower import challenge
    policy.goal = challenge(policy, view, Goal)
    return policy.goal.key


def test_the_walk_goes_on_with_a_catch_in_the_party(walk):
    policy, view = walk
    catch = replace(view.party[1], trainer_id=view.party[1].trainer_id + 1)
    assert travel(policy, view) == 'tower_travel'
    assert travel(policy, replace(view, party=(*view.party, catch))) == 'tower_travel'
    # A member of the team that is not there is still fetched.
    apart = replace(view, party=(view.party[0], catch), stored=(replace(view.party[1], box=0, position=0),))
    assert travel(policy, apart) == 'collection_activity_team'


def test_only_the_team_itself_turns_the_walk_to_a_nurse(walk):
    policy, view = walk
    lead, second = view.party
    catch = replace(second, trainer_id=second.trainer_id + 1, status=ASLEEP, hp=1)
    policy.goal = replace(policy.goal, key='tower_travel')
    assert policy.heal.offer(policy, replace(view, party=(lead, second, catch)))[0] is None
    tired = replace(view, party=(lead, replace(second, status=ASLEEP), catch))
    assert policy.heal.offer(policy, tired)[0].key == 'heal'
    # On any other walk the catch counts like the rest.
    policy.goal = replace(policy.goal, key='route_34')
    assert policy.heal.offer(policy, replace(view, party=(lead, second, catch)))[0].key == 'heal'
